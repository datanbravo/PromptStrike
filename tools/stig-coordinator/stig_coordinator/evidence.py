"""PR #81 evidence adapter. No subprocesses, test imports, or artifact reads."""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from typing import Protocol

from .models import Completeness, Coverage, MachineEvidence, Outcome, TestObservation
from .validation import (
    COMMIT, SHA256, InvalidInput, array, choice, fields, pytest_node,
    relative_path, string, unique, version_one,
)

CJ_IDS = ("V-222585", "V-222604", "V-222609", "V-222612")
TARGET = "isolated controlled fixtures; no live scanner or customer VM"
VERSION = r"[0-9]+(?:\.[0-9]+)*(?:(?:a|b|rc)[0-9]+)?(?:\.post[0-9]+)?(?:\.dev[0-9]+)?(?:\+[a-z0-9]+(?:[._-][a-z0-9]+)*)?"


@dataclass(frozen=True)
class EvidenceBundle:
    schema: str
    schema_version: int
    owner: str
    generated_at: str
    repository_commit: str
    working_tree_dirty: bool
    tested_source_sha256: str
    benchmark_sha256: str
    source_files: tuple[tuple[str, str], ...]
    environment: tuple[tuple[str, str], ...]
    packages: tuple[tuple[str, str], ...]
    junit_file: str
    junit_sha256: str
    controls: tuple[MachineEvidence, ...]


class EvidenceAdapter(Protocol):
    def parse(self, value, registry) -> EvidenceBundle: ...


def _run(value):
    fields(value, ("repository_commit", "working_tree_dirty", "tested_source_sha256",
                   "source_files", "environment"))
    string(value["repository_commit"], COMMIT)
    if type(value["working_tree_dirty"]) is not bool:
        raise InvalidInput("Expected a boolean dirty flag")
    files = value["source_files"]
    if not isinstance(files, dict) or not 1 <= len(files) <= 512:
        raise InvalidInput("Invalid tested-source manifest")
    for name, digest in files.items():
        relative_path(name)
        if name not in ("pytest.ini", "scripts/collect_assessment_evidence.py",
                        "tests/test_assessment_evidence.py") and not (
            name.endswith(".py") and name.startswith(("src/promptstrike/", "tests/security/"))
        ):
            raise InvalidInput("Unexpected tested-source path")
        string(digest, SHA256)
    manifest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    choice(value["tested_source_sha256"], (manifest,))
    env = fields(value["environment"], ("python", "system", "release", "machine", "packages", "target_kind"))
    choice(env["target_kind"], (TARGET,))
    choice(env["system"], ("Darwin", "Linux", "Windows"))
    for key in ("release", "machine"):
        string(env[key], r"[A-Za-z0-9][A-Za-z0-9_.+-]*", limit=128)
    string(env["python"], VERSION, limit=96)
    for version in fields(env["packages"], ("pytest", "fastapi", "pydantic", "psycopg")).values():
        string(version, VERSION, limit=96)
    return value


def _observation(value):
    fields(value, ("check_id", "machine_status", "observed"))
    outcome = Outcome(choice(value["machine_status"], tuple(Outcome)))
    observed = choice(value["observed"], (
        "Assertions satisfied" if outcome == Outcome.PASS else "Review the local JUnit artifact",
    ))
    return TestObservation(pytest_node(value["check_id"]), outcome, observed)


def _control(value, control):
    fields(value, ("v_id", "rule_id", "checks", "review", "missing_checks",
                   "machine_status", "counts", "scope"))
    choice(value["rule_id"], (control.rule_id,))
    # Recognize the producer's placeholder without accepting it as a decision.
    choice(value["review"], ({"status": "Not Reviewed", "reviewer": None, "rationale": None},))
    scope = choice(value["scope"], (
        "Team 10 assessment backend checks only; not whole-application compliance",
    ))
    if control.candidate is None:
        raise InvalidInput("No pinned PR #81 node mapping")
    observations = tuple(_observation(item) for item in array(value["checks"], 128))
    seen = set(unique(item.pytest_node_id for item in observations))
    missing = unique(pytest_node(item) for item in array(value["missing_checks"], 128))
    expected = set(control.candidate.pytest_node_ids)
    if not seen <= expected or set(missing) != expected - seen:
        raise InvalidInput("Test observations do not match the pinned node mapping")
    statuses = [item.outcome for item in observations]
    counts = fields(value["counts"], tuple(Outcome))
    if any(type(counts[key]) is not int or counts[key] != statuses.count(key) for key in Outcome):
        raise InvalidInput("Machine counts do not match observations")
    outcome = next(
        (item for item in (Outcome.ERROR, Outcome.FAIL, Outcome.SKIPPED) if item in statuses),
        Outcome.SKIPPED if missing else Outcome.PASS,
    )
    choice(value["machine_status"], (outcome,))
    ran = sum(status in (Outcome.PASS, Outcome.FAIL) for status in statuses)
    coverage = Coverage.NONE if not ran else (
        Coverage.COMPLETE if ran == len(expected) else Coverage.PARTIAL
    )
    # The receipt supplies a digest and basename. This adapter never verifies the raw XML.
    return MachineEvidence(
        control.control_id, outcome, coverage, Completeness.INSUFFICIENT, scope,
        observations, missing, control.rule_id,
    )


class ChristianV1Adapter:
    def parse(self, value, registry):
        fields(value, ("schema_version", "owner", "generated_at", "benchmark", "run", "junit", "controls"))
        version_one(value["schema_version"])
        owner = choice(value["owner"], ("Christian Lopez-Matulessy",))
        generated = string(value["generated_at"], limit=64)
        try:
            date = datetime.fromisoformat(generated)
        except ValueError as error:
            raise InvalidInput("Invalid evidence timestamp") from error
        if date.tzinfo is None:
            raise InvalidInput("Evidence timestamp requires an offset")
        controls = {control.control_id: control for control in registry.controls}
        benchmark = controls[CJ_IDS[0]].benchmark
        choice(value["benchmark"], ({
            "name": benchmark.name, "version": "6", "release": "5",
            "source": benchmark.url, "archive_sha256": benchmark.archive_sha256,
        },))
        run = _run(value["run"])
        junit = fields(value["junit"], ("file", "sha256"))
        junit_file = relative_path(junit["file"])
        if "/" in junit_file or not junit_file.endswith(".xml"):
            raise InvalidInput("Expected a JUnit XML basename")
        junit_digest = string(junit["sha256"], SHA256)
        results = {}
        for item in array(value["controls"], len(CJ_IDS)):
            if not isinstance(item, dict):
                raise InvalidInput("Expected an assessment result object")
            key = choice(item.get("v_id"), CJ_IDS)
            if key in results:
                raise InvalidInput("Duplicate assessment control")
            results[key] = _control(item, controls[key])
        if set(results) != set(CJ_IDS) or not any(row.observations for row in results.values()):
            raise InvalidInput("Expected four assessment groups and at least one observation")
        env = run["environment"]
        return EvidenceBundle(
            "cj-assessment-evidence", 1, owner, generated, run["repository_commit"],
            run["working_tree_dirty"], run["tested_source_sha256"], benchmark.archive_sha256,
            tuple(sorted(run["source_files"].items())),
            tuple(sorted((key, val) for key, val in env.items() if key != "packages")),
            tuple(sorted(env["packages"].items())), junit_file, junit_digest,
            tuple(results[key] for key in CJ_IDS),
        )
