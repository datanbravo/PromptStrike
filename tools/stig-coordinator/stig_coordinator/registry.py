"""Adapter for Jack's proposed PR #82 registry v1."""
from dataclasses import dataclass
from pathlib import Path

from .models import ApplicabilityRecord
from .validation import (
    COMMIT, SHA256, InvalidInput, array, choice, fields, load_json, pytest_node,
    relative_path, string, unique, version_one,
)

DEFAULT_REGISTRY = Path(__file__).with_name("data") / "control-registry.json"
SRS_IDS = {
    "application": tuple(f"V-{number}" for number in (
        222399, 222400, 222403, 222404, 222425, 222430, 222432, 222522, 222536,
        222542, 222543, 222550, 222551, 222554, 222555, 222577, 222578, 222585,
        222588, 222589, 222596, 222601, 222602, 222604, 222607, 222608, 222609,
        222612, 222620, 222642, 222643, 222658, 222659, 222662,
    )),
    "container": (
        "V-233096", "V-233118", "V-233185", "V-233220", "V-233224", "V-233289",
        "V-233290", "V-278968",
    ),
}
EXPECTED_IDS = SRS_IDS["application"] + SRS_IDS["container"]
BENCHMARK_NAMES = {
    "application": "Application Security and Development STIG",
    "container": "Container Platform Security Requirements Guide",
}
BENCHMARK_VERSIONS = {"application": "V6R5", "container": "V2R5"}
SOURCE_URL = r"https://dl\.dod\.cyber\.mil/wp-content/uploads/stigs/zip/[A-Za-z0-9_]+\.zip"
CONTROL_FIELDS = (
    "control_id", "benchmark", "rule_id", "check_id", "fix_id", "severity",
    "evidence_owner", "owner_confirmation", "applicability_condition",
    "applicability_state", "procedure_id", "mode", "check_procedure",
    "fix_guidance", "expected_evidence", "approved_runner_check_ids",
    "supplemental_evidence_ids",
)


@dataclass(frozen=True)
class Benchmark:
    family: str
    name: str
    version: str
    benchmark_date: str
    url: str
    archive_sha256: str
    xccdf_member: str


@dataclass(frozen=True)
class Candidate:
    group_id: str
    source_commit: str
    definition: str
    pytest_node_ids: tuple[str, ...]
    scope: str
    approval: str


@dataclass(frozen=True)
class Control:
    control_id: str
    benchmark: Benchmark
    rule_id: str
    stig_check_id: str
    stig_fix_id: str
    severity: str
    evidence_owner: str
    owner_confirmation: str
    applicability: ApplicabilityRecord
    procedure_id: str
    mode: str
    check_procedure: str
    fix_guidance: str
    expected_evidence: str
    supplemental_evidence_ids: tuple[str, ...]
    candidate: Candidate | None


@dataclass(frozen=True)
class Registry:
    source_commit: str
    benchmark_selection: str
    controls: tuple[Control, ...]


def _benchmark(family, value):
    fields(value, ("name", "version", "benchmark_date", "url", "archive_sha256", "xccdf_member"))
    choice(value["name"], (BENCHMARK_NAMES[family],))
    choice(value["version"], (BENCHMARK_VERSIONS[family],))
    choice(value["benchmark_date"], ("2026-09-30",))
    string(value["url"], SOURCE_URL)
    string(value["archive_sha256"], SHA256)
    relative_path(value["xccdf_member"])
    return Benchmark(family=family, **value)


def _candidate(value):
    fields(value, ("group_id", "source_commit", "definition", "pytest_node_ids", "scope", "approval"))
    nodes = unique(pytest_node(node) for node in array(value["pytest_node_ids"], 128))
    if not nodes:
        raise InvalidInput("A candidate group must identify at least one test")
    return Candidate(
        string(value["group_id"], r"cj\.[a-z0-9_]+"),
        string(value["source_commit"], COMMIT),
        string(value["definition"], r"https://github\.com/[A-Za-z0-9_./-]+"),
        nodes,
        string(value["scope"]),
        choice(value["approval"], ("pending_runner_owner_review",)),
    )


def _control(value, benchmarks):
    fields(value, CONTROL_FIELDS, ("candidate_runner_checks",))
    family = choice(value["benchmark"], tuple(BENCHMARK_NAMES))
    control_id = choice(value["control_id"], SRS_IDS[family])
    number = control_id.removeprefix("V-")
    choice(value["approved_runner_check_ids"], ([],))
    return Control(
        control_id, benchmarks[family],
        string(value["rule_id"], rf"SV-{number}r[0-9]+_rule"),
        string(value["check_id"], r"C-[0-9]+r[0-9]+_chk"),
        string(value["fix_id"], r"F-[0-9]+r[0-9]+_fix"),
        choice(value["severity"], ("high",)),
        string(value["evidence_owner"]),
        choice(value["owner_confirmation"], ("proposed",)),
        ApplicabilityRecord(
            string(value["applicability_condition"]),
            choice(value["applicability_state"], ("conditional", "review_required")),
        ),
        choice(value["procedure_id"], (f"PS-{number}",)),
        choice(value["mode"], ("manual_review", "isolated_test_and_review")),
        string(value["check_procedure"]),
        string(value["fix_guidance"]),
        string(value["expected_evidence"]),
        unique(string(item, r"E-[0-9]+") for item in array(value["supplemental_evidence_ids"], 128)),
        _candidate(value["candidate_runner_checks"]) if "candidate_runner_checks" in value else None,
    )


def parse_registry(value):
    fields(value, ("schema_version", "srs_section", "source_commit", "srs_count",
                   "benchmark_selection", "benchmarks", "controls"))
    version_one(value["schema_version"])
    choice(value["srs_section"], ("3.4.2",))
    counts = {
        "application_prose_per_assignment": 32, "application_listed": 34,
        "container_listed": 8, "total_listed": 42,
    }
    supplied_counts = fields(value["srs_count"], counts)
    if any(type(supplied_counts[key]) is not int or supplied_counts[key] != count
           for key, count in counts.items()):
        raise InvalidInput("Unexpected SRS inventory counts")
    selection = choice(value["benchmark_selection"], ("proposed_pending_team_confirmation",))
    source_commit = string(value["source_commit"], COMMIT)
    benchmarks = {
        family: _benchmark(family, item)
        for family, item in fields(value["benchmarks"], BENCHMARK_NAMES).items()
    }
    controls = {}
    for item in array(value["controls"], len(EXPECTED_IDS)):
        control = _control(item, benchmarks)
        if control.control_id in controls:
            raise InvalidInput("Duplicate STIG control")
        controls[control.control_id] = control
    if set(controls) != set(EXPECTED_IDS):
        raise InvalidInput("Registry does not contain all 42 SRS controls")
    for attribute in ("rule_id", "stig_check_id", "stig_fix_id"):
        unique(getattr(control, attribute) for control in controls.values())
    candidates = [control.candidate for control in controls.values() if control.candidate]
    unique(candidate.group_id for candidate in candidates)
    unique(node for candidate in candidates for node in candidate.pytest_node_ids)
    return Registry(source_commit, selection, tuple(controls[key] for key in EXPECTED_IDS))


def load_registry(path=DEFAULT_REGISTRY):
    return parse_registry(load_json(path))
