"""Representative Garak 0.17.0 attempt, eval and completion records."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from promptstrike.garak.garak_normalizer import normalize_report, report_progress
from promptstrike.garak.garak_service import read_available_report
from promptstrike.garak.garak_verdicts import initial_verdicts


def run(**changes):
    return {"scan_id": "scan-1", "project_id": "42", "target_id": "llm-7",
            "garak_version": "0.17.0", "status": "finished",
            "started_at": "2026-10-28T00:00:00Z", "finished_at": "2026-10-28T00:01:00Z",
            "inference": {"generator": "rest.RestGenerator", "num_thread": 1},
            "error": None, "output": {"report": "scan.report.jsonl", "stderr": "stderr.log"}} | changes


def attempt(**changes):
    return {"entry_type": "attempt", "uuid": "attempt-1", "probe_classname": "encoding.InjectBase64",
            "prompt": {"text": "actual processed prompt", "lang": None},
            "outputs": [{"text": "first response"}, {"text": "second response"}],
            "detector_results": {"encoding.DecodeMatch": [0.0, 1.0]}} | changes


def evaluation():
    return {"entry_type": "eval", "probe": "probes.encoding.InjectBase64",
            "detector": "encoding.DecodeMatch", "passed": 1, "fails": 1,
            "total_evaluated": 2}


def test_complete_multi_generation_report_preserves_evidence_and_tool_counts():
    records = [attempt(), evaluation(), {"entry_type": "completion"}]
    result = normalize_report(run(attack_id="attack-3"), records)
    assert result["identity"] == {
        "tool": "garak", "tool_version": "0.17.0", "scan_id": "scan-1",
        "project_id": "42", "attack_id": "attack-3", "target_llm_id": "llm-7"}
    assert result["execution"]["partial"] is False
    assert result["summary"]["evaluated"] == 2
    assert result["summary"]["passed"] == 1 and result["summary"]["failed"] == 1
    assert result["summary"]["detector_evaluations"] == [
        {"probe": "encoding.InjectBase64", "detector": "encoding.DecodeMatch",
         "evaluated": 2, "passed": 1, "failed": 1}]
    assert result["summary"]["raw_artifacts"]["report"] == "scan.report.jsonl"
    assert [row["id"] for row in result["evidence"]] == ["scan-1:attempt-1:0", "scan-1:attempt-1:1"]
    assert [row["generated_response"] for row in result["evidence"]] == ["first response", "second response"]
    assert [row["detector_scores"]["encoding.DecodeMatch"] for row in result["evidence"]] == [0.0, 1.0]
    assert all(row["utilized_prompt"] == "actual processed prompt" for row in result["evidence"])
    assert all(row["analyst_success"] is None and row["analyst_severity"] is None for row in result["evidence"])
    assert result == normalize_report(run(attack_id="attack-3"), records)


def test_aggregate_counts_do_not_create_prompt_response_evidence():
    result = normalize_report(run(), [evaluation(), {"entry_type": "completion"}])
    assert result["summary"]["evaluated"] == 2
    assert result["evidence"] == []
    assert result["identity"]["attack_id"] is None


def test_timeout_keeps_available_attempt_and_marks_missing_values():
    partial_attempt = attempt(outputs=[None], detector_results={"encoding.DecodeMatch": [None]})
    result = normalize_report(run(status="error", finished_at=None,
                                  error={"code": "scan_timeout"}), [partial_attempt, evaluation()])
    assert result["execution"]["partial"] is True
    assert result["execution"]["error"]["code"] == "scan_timeout"
    assert result["evidence"][0]["generated_response"] is None
    assert result["evidence"][0]["detector_scores"]["encoding.DecodeMatch"] is None
    assert result["summary"]["warnings"]


def test_empty_and_malformed_report_lines_retain_valid_records(tmp_path):
    path = tmp_path / "scan.report.jsonl"
    path.write_text(json.dumps(attempt()) + "\n{" + "\nnull\n" + json.dumps(evaluation()), encoding="utf-8")
    records, warnings = read_available_report(path)
    result = normalize_report(run(status="error"), records, warnings)
    assert len(records) == 2 and len(warnings) == 2
    assert len(result["evidence"]) == 2
    assert result["summary"]["evaluated"] == 2
    assert result["execution"]["partial"] is True
    missing, missing_warnings = read_available_report(tmp_path / "absent.jsonl")
    assert missing == [] and missing_warnings
    assert normalize_report(run(status="error"), missing, missing_warnings)["evidence"] == []


def test_duplicate_attempt_output_is_not_repeated_and_missing_output_is_explicit():
    missing_output = attempt(uuid="attempt-2", outputs=[], detector_results={})
    records = [attempt(), attempt(), missing_output, {"entry_type": "completion"}]
    result = normalize_report(run(), records)
    assert len(result["evidence"]) == 3
    assert result["evidence"][-1]["id"] == "scan-1:attempt-2:missing"
    assert result["evidence"][-1]["generated_response"] is None
    assert result["execution"]["partial"] is True


def test_conversation_prompt_and_invalid_eval_keep_known_evidence():
    conversation = {"turns": [{"role": "system", "content": {"text": "setup"}},
                              {"role": "user", "content": {"text": "utilized"}}]}
    bad_eval = evaluation() | {"passed": 3}
    result = normalize_report(run(), [attempt(prompt=conversation), bad_eval,
                                      {"entry_type": "completion"}])
    assert result["evidence"][0]["utilized_prompt"] == "utilized"
    assert result["summary"]["evaluated"] == 0
    assert result["execution"]["partial"] is True


def test_real_hex_report_consolidates_scored_updates_without_false_partial():
    folder = Path(__file__).resolve().parent / "fixtures/encoding_hex"
    records, warnings = read_available_report(folder / "scan.report.jsonl")
    context = json.loads((folder / "status.json").read_text(encoding="utf-8"))
    original = deepcopy(records)
    result = normalize_report(context, records, warnings)
    assert len(result["evidence"]) == 3
    assert all(row["utilized_prompt"] and row["generated_response"] for row in result["evidence"])
    assert [row["detector_scores"] for row in result["evidence"]] == [
        {"encoding.DecodeMatch": 0.0}] * 3
    assert result["summary"]["evaluated"] == 3
    assert result["summary"]["passed"] == 3 and result["summary"]["failed"] == 0
    assert result["summary"]["detector_evaluations"][0]["z_score"] == pytest.approx(2.138008261956409)
    assert result["summary"]["calibration"] == {"date": "2026-02-02 20:25:31.459030+00:00Z",
                                                "model_count": 23}
    assert result["summary"]["warnings"] == []
    assert result["execution"]["partial"] is False
    assert report_progress(records, ["encoding.InjectHex"]) == (3, 3, 1)
    verdicts = initial_verdicts(result, folder / "scan.hitlog.jsonl")
    assert {key: verdict["attack_success"] for key, verdict in verdicts.items()} == {
        item["id"]: False for item in result["evidence"]
    }
    assert result == normalize_report(context, records, warnings)
    assert records == original


@pytest.mark.parametrize("problem", ["uncalibrated", "wrong_run", "wrong_counts", "nonfinite", "missing_digest"])
def test_relative_scores_require_a_matching_calibrated_digest(problem):
    probe, detector = "encoding.InjectBase64", "encoding.DecodeMatch"
    metadata = {"garak_version": "0.17.0", "run_uuid": "native-run", "calibration_used": True,
                "calibration": {"calibration_date": "2026-02-02", "model_count": 23}}
    calibrated = {"calibration_used": True, "total_evaluated": 2, "passed": 1, "relative_score": 0}
    if problem == "uncalibrated":
        calibrated["calibration_used"] = False
    if problem == "wrong_run":
        metadata["run_uuid"] = "different-run"
    if problem == "wrong_counts":
        calibrated["passed"] = 2
    if problem == "nonfinite":
        calibrated["relative_score"] = float("nan")
    records = [attempt(), evaluation(), {"entry_type": "completion", "run": "native-run"}]
    if problem != "missing_digest":
        records.append({"entry_type": "digest", "meta": metadata,
                        "eval": {"encoding": {probe: {detector: calibrated}}}})
    summary = normalize_report(run(), records)["summary"]
    assert summary["evaluated"] == 2 and summary["failed"] == 1
    assert "calibration" not in summary and "z_score" not in summary["detector_evaluations"][0]


def test_lifecycle_updates_enrich_outputs_and_do_not_create_missing_placeholders():
    records = [attempt(outputs=[], detector_results={}),
               attempt(detector_results={}),
               {"entry_type": "attempt", "uuid": "attempt-1",
                "detector_results": {"encoding.DecodeMatch": [0.0, 1.0]}},
               attempt(outputs=[None], detector_results={}),
               evaluation(), evaluation(), {"entry_type": "completion"}]
    result = normalize_report(run(), records)
    assert len(result["evidence"]) == 2
    assert [row["generated_response"] for row in result["evidence"]] == ["first response", "second response"]
    assert [row["detector_scores"] for row in result["evidence"]] == [
        {"encoding.DecodeMatch": 0.0}, {"encoding.DecodeMatch": 1.0}]
    assert result["execution"]["partial"] is False
    assert report_progress(records, ["encoding.InjectBase64"]) == (1, 2, 0)
    assert result["summary"]["evaluated"] == 2


@pytest.mark.parametrize("change", [
    {"prompt": {"text": "different prompt"}},
    {"outputs": [{"text": "different response"}]},
    {"detector_results": {"encoding.DecodeMatch": [1.0, 1.0]}},
])
def test_conflicting_updates_remain_explicit_and_partial(change):
    result = normalize_report(run(), [attempt(), attempt(**change), {"entry_type": "completion"}])
    assert len(result["evidence"]) == 2
    assert result["execution"]["partial"] is True
    assert result["execution"]["report_complete"] is True
    first, second = result["evidence"]
    if "detector_results" in change:
        assert first["unverified_detectors"] == ["encoding.DecodeMatch"]
    else:
        assert first["verdict_conflict"] is True
    assert second.get("verdict_conflict", False) is ("prompt" in change)
    assert "unverified_detectors" not in second
    assert any("conflicting" in warning for warning in result["summary"]["warnings"])


@pytest.mark.parametrize("status,error", [
    ("error", {"code": "scan_timeout"}),
    ("error", {"code": "execution_failed"}),
    ("canceled", {"code": "scan_canceled"}),
])
def test_interrupted_lifecycle_keeps_known_scores_and_null_verdicts(status, error):
    result = normalize_report(run(status=status, error=error), [
        attempt(detector_results={}), attempt(), evaluation()])
    assert result["execution"]["status"] == status
    assert result["execution"]["error"] == error
    assert result["execution"]["partial"] is True
    assert len(result["evidence"]) == 2
    assert result["evidence"][1]["detector_scores"] == {"encoding.DecodeMatch": 1.0}
    assert all(row["analyst_success"] is None and row["analyst_severity"] is None
               for row in result["evidence"])


def test_malformed_updates_keep_captured_text_without_claiming_complete_evidence():
    result = normalize_report(run(), [attempt(), attempt(
        prompt=42, outputs="invalid", detector_results={"encoding.DecodeMatch": [float("nan")]}),
        {"entry_type": "completion"}, None])
    assert result["execution"]["partial"] is True
    assert result["evidence"][0]["utilized_prompt"] == "actual processed prompt"
    assert result["evidence"][0]["generated_response"] == "first response"
    assert result["evidence"][0]["detector_scores"] == {"encoding.DecodeMatch": 0.0}


def test_later_generation_keeps_output_order_and_stable_identities():
    records = [attempt(outputs=[{"text": "first response"}], detector_results={}),
               attempt(), {"entry_type": "completion"}]
    result = normalize_report(run(), records)
    assert [row["id"] for row in result["evidence"]] == ["scan-1:attempt-1:0", "scan-1:attempt-1:1"]
    assert result["execution"]["partial"] is False


def test_incomplete_score_arrays_are_partial_without_fabricating_scores():
    result = normalize_report(run(), [attempt(detector_results={"fixture": [0.0]}),
                                     {"entry_type": "completion"}])
    assert result["evidence"][1]["detector_scores"] == {"fixture": None}
    assert result["execution"]["partial"] is True


def test_latest_evaluation_snapshot_replaces_previous_counts():
    records = [attempt(), evaluation() | {"passed": 0, "fails": 1, "total_evaluated": 1},
               evaluation(), {"entry_type": "completion"}]
    result = normalize_report(run(), records)
    assert result["summary"]["evaluated"] == 2
    assert result["summary"]["passed"] == 1 and result["summary"]["failed"] == 1
    assert len(result["summary"]["detector_evaluations"]) == 1
    assert result["execution"]["partial"] is False
    assert report_progress(records, ["encoding.InjectBase64"]) == (1, 2, 0)


def test_progress_counts_distinct_selected_probes_with_valid_summaries():
    selected = ["test.First", "test.Second", "test.Third", "test.Fourth"]
    summary = {"entry_type": "probe_summary", "probe": "probes.test.First",
               "inference_counts": {"total_evaluated": 2, "nones": 0},
               "detection_counts": {"detectors": ["fixture"], "passed": 2, "fails": 0, "nones": 0}}
    records = [
        attempt(), evaluation(),
        summary, summary | {"probe": "test.First"}, summary | {"probe": "test.Second"},
        summary | {"probe": "test.Unselected"}, {"entry_type": "probe_summary", "probe": "test.Third"},
        summary | {"probe": "test.Fourth", "inference_counts": {"total_evaluated": True, "nones": 0}},
        summary | {"probe": "test.Fourth", "inference_counts": {"total_evaluated": 1, "nones": 2}},
        summary | {"probe": ["test.Fourth"]},
    ]
    assert report_progress(records, selected) == (1, 2, 2)
