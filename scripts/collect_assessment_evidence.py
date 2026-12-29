"""Convert CJ's pytest JUnit output to scoped evidence for the shared runner."""
import argparse
import ast
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from xml.etree import ElementTree

RULES = {
    "V-222585": "SV-222585r961122_rule",
    "V-222604": "SV-222604r961158_rule",
    "V-222609": "SV-222609r961656_rule",
    "V-222612": "SV-222612r961665_rule",
}
BENCHMARK = {
    "name": "Application Security and Development STIG", "version": "6", "release": "5",
    "source": "https://dl.dod.cyber.mil/wp-content/uploads/stigs/zip/U_ASD_V6R5_STIG.zip",
    "archive_sha256": "b73e8a74d591982d49cdc9e0c5c0023b37ab87d91f3f3f150d6dab8baa23c435",
}
MAX_JUNIT_BYTES = 8 * 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]
CHECK_FILE = "tests/security/test_assessment_security.py"
CLASS_CONTROLS = {
    "TestSecureFailure": "V-222585", "TestCommandInjection": "V-222604",
    "TestInputHandling": "V-222609", "TestBounds": "V-222612",
}
TARGET_KIND = "isolated controlled fixtures; no live scanner or customer VM"
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+)*(?:(?:a|b|rc)[0-9]+)?(?:\.post[0-9]+)?(?:\.dev[0-9]+)?(?:\+[a-z0-9]+(?:[._-][a-z0-9]+)*)?")


def json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Assessment metadata contains duplicate fields")
        result[key] = value
    return result


def validate_run(value):
    try:
        run = json.loads(value, object_pairs_hook=json_object)
    except (TypeError, RecursionError) as error:
        raise ValueError("Invalid assessment run metadata") from error
    fields = {"repository_commit", "working_tree_dirty", "tested_source_sha256", "source_files", "environment"}
    if not isinstance(run, dict) or set(run) != fields:
        raise ValueError("Assessment run metadata has missing or unknown fields")
    if not isinstance(run["repository_commit"], str) or not re.fullmatch(r"[0-9a-f]{40}", run["repository_commit"]):
        raise ValueError("Invalid repository commit")
    if type(run["working_tree_dirty"]) is not bool:
        raise ValueError("Invalid working tree status")
    files = run["source_files"]
    if not isinstance(files, dict) or not files:
        raise ValueError("Assessment source manifest is missing")
    for name, digest in files.items():
        path = PurePosixPath(name)
        allowed = name in {"pytest.ini", "scripts/collect_assessment_evidence.py", "tests/test_assessment_evidence.py"} or (
            name.endswith(".py") and name.startswith(("src/promptstrike/", "tests/security/"))
        )
        if (not allowed or path.is_absolute() or ".." in path.parts or path.as_posix() != name
                or not re.fullmatch(r"[A-Za-z0-9_./-]+", name)):
            raise ValueError("Invalid assessment source path")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid assessment source hash")
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    if run["tested_source_sha256"] != digest:
        raise ValueError("Assessment source manifest hash does not match")
    environment = run["environment"]
    if not isinstance(environment, dict) or set(environment) != {"python", "system", "release", "machine", "packages", "target_kind"}:
        raise ValueError("Assessment environment has missing or unknown fields")
    packages = environment["packages"]
    if not isinstance(packages, dict) or set(packages) != {"pytest", "fastapi", "pydantic", "psycopg"}:
        raise ValueError("Invalid assessment package metadata")
    for version in [environment["python"], *packages.values()]:
        if not isinstance(version, str) or len(version) > 96 or not VERSION.fullmatch(version):
            raise ValueError("Invalid public runtime version")
    if not isinstance(environment["system"], str) or environment["system"] not in {"Darwin", "Linux", "Windows"}:
        raise ValueError("Invalid public operating system")
    for key, maximum in (("release", 128), ("machine", 32)):
        text = environment[key]
        if not isinstance(text, str) or not 1 <= len(text) <= maximum or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*", text):
            raise ValueError("Invalid public platform metadata")
    if environment["target_kind"] != TARGET_KIND:
        raise ValueError("Unexpected assessment target scope")
    return run


def approved_checks():
    checks = {}
    tree = ast.parse((ROOT / CHECK_FILE).read_text(encoding="utf-8"))
    for group in tree.body:
        if not isinstance(group, ast.ClassDef) or group.name not in CLASS_CONTROLS:
            continue
        for test in group.body:
            if not isinstance(test, ast.FunctionDef) or not test.name.startswith("test_"):
                continue
            names = [f"{CHECK_FILE}::{group.name}::{test.name}"]
            for decorator in test.decorator_list:
                if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute) or decorator.func.attr != "parametrize":
                    continue
                ids = next((item.value for item in decorator.keywords if item.arg == "ids"), None)
                values = ast.literal_eval(ids if ids is not None else decorator.args[1])
                if not isinstance(values, (list, tuple)) or not values or any(
                    not isinstance(item, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", item) for item in values
                ):
                    raise ValueError("Assessment check needs explicit safe parameter IDs")
                names = [f"{name}[{item}]" for name in names for item in values]
            for name in names:
                if name in checks:
                    raise ValueError("Assessment check identity is duplicated")
                checks[name] = CLASS_CONTROLS[group.name]
    return checks


def properties(element):
    result = {}
    for item in element.findall("./properties/property"):
        name, value = item.get("name"), item.get("value")
        if name in result and result[name] != value:
            raise ValueError("JUnit contains conflicting check properties")
        result[name] = value
    return result


def summarize(statuses, missing_checks=()):
    for status in ("ERROR", "FAIL", "SKIPPED"):
        if status in statuses:
            return status
    return "PASS" if statuses and not missing_checks else "SKIPPED"


def collect(junit_path):
    with Path(junit_path).open("rb") as stream:
        raw = stream.read(MAX_JUNIT_BYTES + 1)
    if len(raw) > MAX_JUNIT_BYTES:
        raise ValueError("JUnit evidence exceeds the supported file size")
    text = raw.decode("utf-8-sig")
    if "\x00" in text or "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("JUnit evidence cannot contain document or entity declarations")
    root = ElementTree.fromstring(text)
    if root.tag not in {"testsuite", "testsuites"}:
        raise ValueError("Expected a JUnit testsuite or testsuites document")
    metadata = [p.get("value") for p in root.findall(".//property")
                if p.get("name") == "assessment_evidence_metadata"]
    if not metadata:
        raise ValueError("JUnit is missing the assessment run metadata")
    run = validate_run(metadata[0])
    if any(validate_run(value) != run for value in metadata[1:]):
        raise ValueError("JUnit contains conflicting assessment run metadata")
    approved = approved_checks()
    seen = set()
    controls = {v_id: {"v_id": v_id, "rule_id": rule, "checks": [],
                        "review": {"status": "Not Reviewed", "reviewer": None, "rationale": None}}
                for v_id, rule in RULES.items()}
    for case in root.findall(".//testcase"):
        props = properties(case)
        v_id = props.get("v_id")
        if v_id not in controls:
            raise ValueError("JUnit contains a test without an assigned assessment V-ID")
        check_id = props.get("check_id")
        if check_id not in approved or approved[check_id] != v_id:
            raise ValueError("JUnit contains an unrecognized assessment check ID")
        if check_id in seen:
            raise ValueError("JUnit contains a duplicate assessment check ID")
        seen.add(check_id)
        status = "PASS"
        for tag, outcome in (("skipped", "SKIPPED"), ("failure", "FAIL"), ("error", "ERROR")):
            if case.find(tag) is not None:
                status = outcome
        controls[v_id]["checks"].append({
            "check_id": check_id, "machine_status": status,
            "observed": "Assertions satisfied" if status == "PASS" else "Review the local JUnit artifact",
        })
    if not any(control["checks"] for control in controls.values()):
        raise ValueError("JUnit contains no assessment checks")
    for control in controls.values():
        statuses = [item["machine_status"] for item in control["checks"]]
        control["missing_checks"] = sorted(name for name, v_id in approved.items()
                                            if v_id == control["v_id"] and name not in seen)
        control["machine_status"] = summarize(statuses, control["missing_checks"])
        control["counts"] = {status: Counter(statuses)[status]
                             for status in ("PASS", "FAIL", "ERROR", "SKIPPED")}
        control["scope"] = "Team 10 assessment backend checks only; not whole-application compliance"
    return {
        "schema_version": 1, "owner": "Christian Lopez-Matulessy",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "benchmark": BENCHMARK, "run": run,
        "junit": {"file": Path(junit_path).name, "sha256": hashlib.sha256(raw).hexdigest()},
        "controls": list(controls.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--junit", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = collect(args.junit)
        if args.output.resolve() == args.junit.resolve():
            raise ValueError("Output must not replace the JUnit input")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    except (OSError, ValueError, ElementTree.ParseError) as error:
        parser.exit(2, "Could not collect assessment evidence: " + type(error).__name__ + "\n")
    print("Assessment evidence written; final STIG review remains Not Reviewed")


if __name__ == "__main__":
    main()
