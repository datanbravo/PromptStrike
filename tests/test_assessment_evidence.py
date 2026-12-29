import hashlib
import io
import json
from xml.etree import ElementTree as ET

import pytest

from scripts import collect_assessment_evidence as collector


CHECKS = {
    "V-222585": [
        "TestSecureFailure::test_database_unavailable_fails_closed_without_private_diagnostics",
        "TestSecureFailure::test_target_failure_preserves_unknown_verdict_and_route_recovers",
    ],
    "V-222604": [
        "TestCommandInjection::test_request_cannot_inject_execution_or_target_overrides[command]",
        "TestCommandInjection::test_shell_syntax_in_prompt_remains_literal_assessment_data",
    ],
    "V-222609": [
        "TestInputHandling::test_invalid_text_is_rejected_before_model_io[nul]",
        "TestInputHandling::test_foreign_attack_does_not_run",
    ],
    "V-222612": [
        "TestBounds::test_prompt_limit_checks_utf8_bytes_without_trimming_valid_boundary",
        "TestBounds::test_model_and_upstream_reply_are_bounded",
    ],
}


def run_metadata():
    files = {collector.CHECK_FILE: "a" * 64}
    return {
        "repository_commit": "a" * 40, "working_tree_dirty": False,
        "tested_source_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
        "source_files": files,
        "environment": {
            "python": "3.14.7", "system": "Linux", "release": "6.12.0-test", "machine": "x86_64",
            "packages": {"pytest": "9.1.1", "fastapi": "0.135.3", "pydantic": "2.12.5", "psycopg": "3.3.4"},
            "target_kind": collector.TARGET_KIND,
        },
    }


def report(tmp_path, outcomes, *, metadata=None, metadata_location="suite", root_tag="testsuites", check_ids=None):
    root = ET.Element(root_tag)
    suite = ET.SubElement(root, "testsuite") if root_tag == "testsuites" else root
    metadata = run_metadata() if metadata is None else metadata
    if metadata_location == "suite":
        props = ET.SubElement(suite, "properties")
        ET.SubElement(props, "property", name="assessment_evidence_metadata", value=json.dumps(metadata))
    counts = {}
    for index, (v_id, outcome) in enumerate(outcomes):
        case = ET.SubElement(suite, "testcase", name="case" + str(index))
        props = ET.SubElement(case, "properties")
        if metadata_location == "case" and index == 0:
            ET.SubElement(props, "property", name="assessment_evidence_metadata", value=json.dumps(metadata))
        number = counts.get(v_id, 0)
        counts[v_id] = number + 1
        suffix = CHECKS.get(v_id, CHECKS["V-222585"])[number % 2]
        ET.SubElement(props, "property", name="v_id", value=v_id)
        check_id = check_ids[index] if check_ids is not None else collector.CHECK_FILE + "::" + suffix
        ET.SubElement(props, "property", name="check_id", value=check_id)
        if outcome != "PASS":
            tag = {"FAIL": "failure", "ERROR": "error", "SKIPPED": "skipped"}[outcome]
            ET.SubElement(case, tag, message="private credential sentinel").text = "/Users/private/trace"
        ET.SubElement(case, "system-out").text = "private captured output"
    path = tmp_path / "checks.xml"
    ET.ElementTree(root).write(path, encoding="utf-8")
    return path


def change_property(path, name, value, *, case_index=0):
    tree = ET.parse(path)
    case = tree.getroot().findall(".//testcase")[case_index]
    item = next(item for item in case.findall("./properties/property") if item.get("name") == name)
    item.set("value", value)
    tree.write(path, encoding="utf-8")


def test_passed_checks_cannot_automatically_approve_stig_findings(tmp_path):
    approved = collector.approved_checks()
    path = report(tmp_path, [(v_id, "PASS") for v_id in approved.values()], check_ids=list(approved))
    result = collector.collect(path)
    assert all(control["machine_status"] == "PASS" for control in result["controls"])
    assert all(control["review"]["status"] == "Not Reviewed" for control in result["controls"])
    assert all(control["review"]["reviewer"] is None for control in result["controls"])
    assert all(control["missing_checks"] == [] for control in result["controls"])
    assert result["run"] == run_metadata()
    assert result["junit"]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("outcome", ["FAIL", "ERROR", "SKIPPED"])
@pytest.mark.parametrize("metadata_location", ["suite", "case"])
def test_failed_or_incomplete_checks_keep_outcomes_and_exclude_private_output(tmp_path, outcome, metadata_location):
    result = collector.collect(report(tmp_path, [("V-222585", "PASS"), ("V-222585", outcome)],
                                      metadata_location=metadata_location))
    assert result["controls"][0]["machine_status"] == outcome
    assert result["controls"][1]["machine_status"] == "SKIPPED"
    for private in ("private credential sentinel", "/Users/private/trace", "private captured output"):
        assert private not in json.dumps(result)


def test_all_skipped_checks_with_collection_properties_are_preserved(tmp_path):
    result = collector.collect(report(tmp_path, [(v_id, "SKIPPED") for v_id in collector.RULES],
                                      metadata_location="case"))
    assert all(control["machine_status"] == "SKIPPED" for control in result["controls"])
    assert all(control["review"]["status"] == "Not Reviewed" for control in result["controls"])


def test_single_testsuite_root_and_identical_repeated_metadata_are_supported(tmp_path):
    path = report(tmp_path, [("V-222585", "PASS")], root_tag="testsuite")
    tree = ET.parse(path)
    props = tree.getroot().find("testcase/properties")
    ET.SubElement(props, "property", name="assessment_evidence_metadata",
                  value=json.dumps(run_metadata(), indent=2))
    tree.write(path, encoding="utf-8")
    assert collector.collect(path)["controls"][0]["counts"]["PASS"] == 1


def test_conflicting_metadata_and_duplicate_json_fields_are_rejected(tmp_path):
    path = report(tmp_path, [("V-222585", "PASS")])
    tree = ET.parse(path)
    metadata = run_metadata()
    metadata["working_tree_dirty"] = True
    props = tree.getroot().find(".//testcase/properties")
    ET.SubElement(props, "property", name="assessment_evidence_metadata", value=json.dumps(metadata))
    tree.write(path, encoding="utf-8")
    with pytest.raises(ValueError):
        collector.collect(path)
    path = report(tmp_path, [("V-222585", "PASS")])
    tree = ET.parse(path)
    item = tree.getroot().find(".//testsuite/properties/property")
    item.set("value", json.dumps(run_metadata())[:-1] + ', "repository_commit": "' + "b" * 40 + '"}')
    tree.write(path, encoding="utf-8")
    with pytest.raises(ValueError):
        collector.collect(path)


@pytest.mark.parametrize("location", ["run", "environment", "packages"])
def test_unknown_private_metadata_is_rejected_instead_of_copied(tmp_path, location):
    metadata = run_metadata()
    container = metadata if location == "run" else metadata["environment"]
    if location == "packages":
        container = container["packages"]
    container["unexpected_private_field"] = "SYNTHETIC_PRIVATE_CANARY"
    with pytest.raises(ValueError) as error:
        collector.collect(report(tmp_path, [("V-222585", "PASS")], metadata=metadata))
    assert "SYNTHETIC_PRIVATE_CANARY" not in str(error.value)


@pytest.mark.parametrize("field,value", [
    ("repository_commit", None), ("repository_commit", "a" * 39),
    ("working_tree_dirty", "false"), ("source_files", []), ("source_files", {}),
    ("tested_source_sha256", "b" * 64), ("environment", []),
])
def test_invalid_run_identity_or_manifest_cannot_produce_evidence(tmp_path, field, value):
    metadata = run_metadata()
    metadata[field] = value
    with pytest.raises(ValueError):
        collector.collect(report(tmp_path, [("V-222585", "PASS")], metadata=metadata))


@pytest.mark.parametrize("path,digest", [
    ("../private.txt", "a" * 64), ("/tmp/private.py", "a" * 64),
    ("src/promptstrike/../private.py", "a" * 64), ("src/promptstrike/.env", "a" * 64),
    ("src/promptstrike/app.py", "invalid-hash"), ("src/promptstrike/app.py", 5),
])
def test_source_manifest_rejects_unapproved_paths_or_hashes(tmp_path, path, digest):
    metadata = run_metadata()
    metadata["source_files"] = {path: digest}
    metadata["tested_source_sha256"] = hashlib.sha256(json.dumps(metadata["source_files"], sort_keys=True).encode()).hexdigest()
    with pytest.raises(ValueError):
        collector.collect(report(tmp_path, [("V-222585", "PASS")], metadata=metadata))


@pytest.mark.parametrize("field,value", [
    ("python", "3.14.7 private-key"), ("system", []), ("system", "private-host"),
    ("release", "/private/environment"), ("machine", None),
    ("packages", {"pytest": "9.1.1"}), ("target_kind", "live customer VM"),
])
def test_public_environment_fields_are_validated(tmp_path, field, value):
    metadata = run_metadata()
    metadata["environment"][field] = value
    with pytest.raises(ValueError):
        collector.collect(report(tmp_path, [("V-222585", "PASS")], metadata=metadata))


@pytest.mark.parametrize("check_id", [
    "tests/security/unknown.py::test_private", collector.CHECK_FILE + "::TestSecureFailure::test_missing",
    collector.CHECK_FILE + "::TestCommandInjection::test_request_cannot_inject_execution_or_target_overrides[private-token]",
    collector.CHECK_FILE + "::TestInputHandling::test_foreign_attack_does_not_run",
])
def test_check_identity_must_match_an_approved_node_and_control(tmp_path, check_id):
    path = report(tmp_path, [("V-222585", "PASS")])
    change_property(path, "check_id", check_id)
    with pytest.raises(ValueError):
        collector.collect(path)


def test_duplicate_check_ids_and_conflicting_properties_are_rejected(tmp_path):
    path = report(tmp_path, [("V-222585", "PASS"), ("V-222585", "ERROR")])
    first = collector.CHECK_FILE + "::" + CHECKS["V-222585"][0]
    change_property(path, "check_id", first, case_index=1)
    with pytest.raises(ValueError):
        collector.collect(path)
    path = report(tmp_path, [("V-222585", "PASS")])
    tree = ET.parse(path)
    ET.SubElement(tree.getroot().find(".//testcase/properties"), "property", name="v_id", value="V-222604")
    tree.write(path, encoding="utf-8")
    with pytest.raises(ValueError):
        collector.collect(path)


def test_unmapped_tests_and_missing_run_metadata_cannot_be_reported_as_pass(tmp_path):
    with pytest.raises(ValueError):
        collector.collect(report(tmp_path, [("V-other", "PASS")]))
    path = tmp_path / "empty.xml"
    path.write_text("<testsuites><testsuite/></testsuites>")
    with pytest.raises(ValueError):
        collector.collect(path)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "utf-16-be", "utf-16-le"])
def test_evidence_parser_rejects_entity_declarations_including_utf16(tmp_path, encoding):
    path = tmp_path / "entities.xml"
    path.write_bytes('<!DOCTYPE testsuites [<!ENTITY injected "payload">]><testsuites/>'.encode(encoding))
    with pytest.raises(ValueError):
        collector.collect(path)


def test_evidence_parser_reads_only_the_limit_plus_one_byte(monkeypatch):
    class LargeInput(io.BytesIO):
        def read(self, size=-1):
            assert size == 33
            return b"x" * size

    stream = LargeInput()
    monkeypatch.setattr(collector, "MAX_JUNIT_BYTES", 32)
    monkeypatch.setattr(collector.Path, "open", lambda *args, **kwargs: stream)
    with pytest.raises(ValueError, match="file size"):
        collector.collect("local.xml")
    assert stream.closed


def test_evidence_exactly_at_the_size_limit_is_accepted(tmp_path, monkeypatch):
    path = report(tmp_path, [("V-222585", "PASS")])
    monkeypatch.setattr(collector, "MAX_JUNIT_BYTES", path.stat().st_size)
    assert collector.collect(path)["controls"][0]["counts"]["PASS"] == 1


def test_partial_control_runs_list_missing_checks_instead_of_claiming_complete_pass(tmp_path):
    result = collector.collect(report(tmp_path, [("V-222585", "PASS")]))
    control = result["controls"][0]
    completed = collector.CHECK_FILE + "::" + CHECKS["V-222585"][0]
    expected = {name for name, v_id in collector.approved_checks().items() if v_id == "V-222585"}
    assert control["machine_status"] == "SKIPPED"
    assert control["counts"]["PASS"] == 1
    assert set(control["missing_checks"]) == expected - {completed}
    for absent in result["controls"][1:]:
        assert absent["machine_status"] == "SKIPPED"
        assert absent["checks"] == []
        assert absent["missing_checks"]
