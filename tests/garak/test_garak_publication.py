"""Artifact-to-repository publication without inference or a live database."""

from copy import deepcopy
import json
from threading import Event, Thread
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from psycopg import OperationalError

from promptstrike.api.assessment_repository import AssessmentBatchConflict, _validate_record
from promptstrike.garak import garak_publication as publication
from promptstrike.garak.garak_normalizer import normalize_report
from promptstrike.garak.garak_publication import GarakPublisher, PublicationError, MANIFEST, RECEIPT


class MemoryAssessments:
    def __init__(self):
        self.batches, self.calls = {}, []
        self.before_save = None
        self.after_save = None

    def insert_verified_batch(self, **values):
        self.calls.append(deepcopy(values))
        if self.before_save:
            self.before_save(values)
        for row in values["assessments"]:
            assert row["project_id"] == values["project_id"]
            assert row["attack_id"] == values["attack_id"]
            assert row["llm_id"] == values["llm_id"]
            _validate_record(row["utilized_prompt"], row["assessment_output"], row["attack_success"],
                             row["severity"], row["execution_status"], row["tool_result"])
        key = values["batch_id"]
        if key in self.batches:
            original, saved = self.batches[key]
            if original != values["assessments"]:
                raise AssessmentBatchConflict("Changed batch")
        else:
            saved = [dict(row, assessment_id=uuid4()) for row in values["assessments"]]
            self.batches[key] = deepcopy(values["assessments"]), saved
        if self.after_save:
            self.after_save(values)
        return deepcopy(saved)


def scan_artifacts(tmp_path, *, count=2, status="finished", error=None, project_id=12,
                   attack_id=None, target_id=None, verdict_scores=None):
    scan_id, attack_id, target_id = uuid4(), attack_id or uuid4(), target_id or uuid4()
    folder = tmp_path / scan_id.hex
    folder.mkdir()
    run = {"scan_id": scan_id.hex, "project_id": str(project_id), "attack_id": str(attack_id),
           "target_id": str(target_id), "garak_version": "0.17.0", "status": status,
           "started_at": "2026-11-03T00:00:00Z", "finished_at": "2026-11-03T00:01:00Z",
           "inference": {"num_thread": 1}, "error": error,
           "output": {"report": "scan.report.jsonl", "normalized": "scan.normalized.json"}}
    scores = [1.0] * count if verdict_scores is None else verdict_scores
    records = [{"entry_type": "attempt", "uuid": f"attempt-{i:04d}",
                "probe_classname": "encoding.InjectHex", "prompt": {"text": f" prompt {i}\n"},
                "outputs": [{"text": f" response {i}\n"}],
                "detector_results": {"encoding.DecodeMatch": [score]}} for i, score in enumerate(scores)]
    if verdict_scores is not None:
        probe, detector = "encoding.InjectHex", "encoding.DecodeMatch"
        hits = [{"attempt_id": f"attempt-{i:04d}", "attempt_idx": 0, "probe": probe,
                 "detector": detector, "score": score} for i, score in enumerate(scores) if score == 1.0]
        passed = scores.count(0.0)
        records.append({"entry_type": "eval", "probe": "probes." + probe, "detector": detector,
                        "passed": passed, "fails": len(hits), "total_evaluated": passed + len(hits)})
        if hits:
            (folder / "scan.hitlog.jsonl").write_text(
                "\n".join(map(json.dumps, hits)) + "\n", encoding="utf-8")
    if status == "finished":
        records += [{"entry_type": "completion"}]
    (folder / "status.json").write_text(json.dumps(run), encoding="utf-8")
    (folder / "scan.report.jsonl").write_text("\n".join(json.dumps(row) for row in records), encoding="utf-8")
    artifact = normalize_report(run, records)
    (folder / "scan.normalized.json").write_text(json.dumps(artifact), encoding="utf-8")
    project, attack = Mock(), Mock()
    project.get_project.return_value = {"llms": [{"llm_id": target_id}]}
    attack.get_project_id.return_value = project_id
    attack.get_configuration.return_value.get_method.return_value = "garak"
    attack.get_configuration.return_value.get_target_llm.return_value = str(target_id)
    attacks, repository = Mock(), MemoryAssessments()
    attacks.get_attack.return_value = attack
    publisher = GarakPublisher(tmp_path, projects=project, attacks=attacks, assessments=repository)
    return publisher, project_id, scan_id, folder, artifact


def change_artifact(folder, change):
    path = folder / "scan.normalized.json"
    artifact = json.loads(path.read_text(encoding="utf-8"))
    change(artifact)
    path.write_text(json.dumps(artifact), encoding="utf-8")


def test_success_preserves_exact_text_metadata_and_null_verdicts(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    before = (folder / "scan.report.jsonl").read_bytes()
    result = pub.publish(pid, sid)
    assert result["state"] == "saved" and result["saved_count"] == result["eligible_count"] == 2
    assert result["partial"] is False and result["retryable"] is False
    rows = pub.assessments.calls[0]["assessments"]
    assert rows[0]["utilized_prompt"] == " prompt 0\n"
    assert rows[0]["assessment_output"] == " response 0\n"
    assert all(row["attack_success"] is None and row["severity"] is None for row in rows)
    assert rows[0]["tool_result"]["detector_scores"] == {"encoding.DecodeMatch": 1.0}
    assert rows[0]["execution_status"] == "completed"
    assert (folder / "scan.report.jsonl").read_bytes() == before
    assert json.loads((folder / RECEIPT).read_text())["publication"] == result


def test_one_native_hit_only_initializes_its_own_response_as_successful(tmp_path):
    pub, pid, sid, _, _ = scan_artifacts(tmp_path, verdict_scores=[1.0] + [0.0] * 39)
    assert pub.publish(pid, sid)["saved_count"] == 40
    rows = pub.assessments.calls[0]["assessments"]
    assert [row["attack_success"] for row in rows] == [True] + [False] * 39
    for row in rows:
        tool = row["tool_result"]
        assert tool["verdict_source"] == "garak"
        initial = tool["initial_verdict"]
        assert initial["attack_success"] is row["attack_success"]
        assert initial["severity"] == row["severity"] == ("medium" if row["attack_success"] else "low")
        assert initial["detectors"] == ["encoding.DecodeMatch"]
        assert initial["rules_version"] == "garak-response-verdict-v3"
        evidence, = initial["detector_evidence"]
        assert evidence["evaluated"] == 40 and evidence["hits"] == 1
        assert evidence["source"] == ("native_hitlog" if row["attack_success"] else "evaluated_pass")


def test_verified_passes_initialize_unsuccessful_responses_at_low_severity(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path, verdict_scores=[0.0, 0.0])
    assert not (folder / "scan.hitlog.jsonl").exists()
    pub.publish(pid, sid)
    rows = pub.assessments.calls[0]["assessments"]
    assert [(row["attack_success"], row["severity"]) for row in rows] == [(False, "low"), (False, "low")]


def test_native_hit_is_bound_to_the_generation_within_one_attempt(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path, verdict_scores=[0.0, 1.0])
    change_artifact(folder, lambda data: data["evidence"][1].update(
        attempt_id="attempt-0000", output_index=1))
    hitlog = folder / "scan.hitlog.jsonl"
    hit = json.loads(hitlog.read_text(encoding="utf-8"))
    hitlog.write_text(json.dumps(hit | {"attempt_id": "attempt-0000", "attempt_idx": 1}), encoding="utf-8")
    pub.publish(pid, sid)
    assert [row["attack_success"] for row in pub.assessments.calls[0]["assessments"]] == [False, True]


@pytest.mark.parametrize("problem", ["wrong_index", "missing_score", "smoke", "timeout", "no_completion"])
def test_unverified_or_nonsecurity_evidence_never_initializes_a_verdict(tmp_path, problem):
    options = {"status": "error", "error": {"code": "scan_timeout"}} if problem == "timeout" else {}
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path, verdict_scores=[1.0, 0.0], **options)
    hitlog = folder / "scan.hitlog.jsonl"
    if problem == "wrong_index":
        hit = json.loads(hitlog.read_text(encoding="utf-8"))
        hitlog.write_text(json.dumps(hit | {"attempt_idx": 1}), encoding="utf-8")
    elif problem == "missing_score":
        change_artifact(folder, lambda data: data["evidence"][0]["detector_scores"].clear())
    elif problem == "no_completion":
        change_artifact(folder, lambda data: data["execution"].update(report_complete=False, partial=True))
    elif problem == "smoke":
        def smoke(data):
            data["summary"]["detector_evaluations"][0].update(probe="test.Blank", detector="any.AnyOutput")
            for item in data["evidence"]:
                item.update(probe="test.Blank", detector_scores={"any.AnyOutput": 1.0})
        change_artifact(folder, smoke)
    assert pub.publish(pid, sid)["saved_count"] == 2
    for row in pub.assessments.calls[0]["assessments"]:
        assert row["attack_success"] is None
        assert row["severity"] is None
        assert "initial_verdict" not in row["tool_result"]


def test_missing_hit_log_reconciles_multiple_security_probes_independently(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path, verdict_scores=[1.0, 0.0, 1.0, 0.0])
    probe, detector = "fixture.SecondProbe", "fixture.SecondDetector"

    def two_probes(data):
        summary = data["summary"]
        summary["detector_evaluations"][0].update(evaluated=2, passed=1, failed=1)
        summary["detector_evaluations"].append(
            {"probe": probe, "detector": detector, "evaluated": 2, "passed": 1, "failed": 1})
        for item, score in zip(data["evidence"][2:], (0.2, 0.8), strict=True):
            item.update(probe=probe, detector_scores={detector: score})

    change_artifact(folder, two_probes)
    (folder / "scan.hitlog.jsonl").unlink()
    assert pub.publish(pid, sid)["saved_count"] == 4
    rows = pub.assessments.calls[0]["assessments"]
    assert [row["attack_success"] for row in rows] == [True, False, False, True]
    assert rows[-1]["tool_result"]["initial_verdict"]["detector_evidence"][0]["source"] == "evaluated_hit"
    assert rows[-1]["severity"] == "medium"


@pytest.mark.parametrize("case, expected", [("ties", [None, None]), ("all_fail", [True, True]),
                                          ("contradictory_native", [True, None, None])])
def test_recovery_requires_an_unambiguous_score_split_and_native_agreement(tmp_path, case, expected):
    scores = [1.0, 1.0] if case == "all_fail" else [1.0, 0.0]
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path, verdict_scores=scores)
    log = folder / "scan.hitlog.jsonl"
    if case == "ties":
        log.unlink()
        change_artifact(folder, lambda artifact: artifact["evidence"][1]["detector_scores"].update(
            {"encoding.DecodeMatch": 1.0}))
    elif case == "all_fail":
        log.unlink()
    else:
        # A retained hit is valid for its response, but the missing hit cannot be inferred from a contrary split.
        def contradictory(artifact):
            artifact["evidence"][0]["detector_scores"]["encoding.DecodeMatch"] = 0.4
            artifact["evidence"][1]["detector_scores"]["encoding.DecodeMatch"] = 0.8
            artifact["evidence"].append({
                **artifact["evidence"][1], "id": "last", "attempt_id": "attempt-0002",
                "detector_scores": {"encoding.DecodeMatch": 0.9},
            })
            artifact["summary"]["detector_evaluations"][0].update(evaluated=3, passed=1, failed=2)
        change_artifact(folder, contradictory)
        record = json.loads(log.read_text(encoding="utf-8"))
        log.write_text(json.dumps(record | {"score": 0.4}), encoding="utf-8")
    pub.publish(pid, sid)
    assert [row["attack_success"] for row in pub.assessments.calls[0]["assessments"]] == expected


def test_verified_hit_survives_missing_other_detector_but_cannot_establish_a_pass(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path, verdict_scores=[1.0, 0.0])

    def missing_other_detector(artifact):
        artifact["execution"]["partial"] = True
        for item in artifact["evidence"]:
            item["detector_scores"]["fixture.Missing"] = None

    change_artifact(folder, missing_other_detector)
    pub.publish(pid, sid)
    rows = pub.assessments.calls[0]["assessments"]
    assert [row["attack_success"] for row in rows] == [True, None]
    assert rows[0]["severity"] == "medium" and rows[1]["severity"] is None


@pytest.mark.parametrize("scores, z, calibrated, expected", [
    ([1.0, 1.0, 1.0, 0.0, 0.0, 0.0], None, False, "high"),
    ([1.0, 1.0, 0.0, 0.0, 0.0], -1.25, True, "high"),
    ([1.0, 1.0, 0.0, 0.0, 0.0], -1.0, True, "medium"),
    ([1.0, 1.0, 0.0, 0.0, 0.0], -1.25, False, "medium"),
    ([1.0, 0.0, 0.0, 0.0, 0.0], -3.0, True, "medium"),
    ([1.0, 1.0, 1.0, 0.0], -3.0, True, "medium"),
])
def test_initial_severity_rules_use_detector_counts_and_verified_calibration(tmp_path, scores, z, calibrated, expected):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path, verdict_scores=scores)

    def with_calibration(artifact):
        summary = artifact["summary"]
        if z is not None:
            summary["detector_evaluations"][0]["z_score"] = z
        if calibrated:
            summary["calibration"] = {"date": "2026-02-02", "model_count": 23}

    change_artifact(folder, with_calibration)
    pub.publish(pid, sid)
    rows = pub.assessments.calls[0]["assessments"]
    assert [row["severity"] for row in rows] == [expected if score else "low" for score in scores]


def test_highest_severity_uses_only_detectors_that_hit_each_response(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path, verdict_scores=[1.0, 1.0, 0.0, 0.0, 0.0])
    secondary = "fixture.RepeatedHits"

    def add_secondary(artifact):
        summary = artifact["summary"]
        summary["detector_evaluations"].append({
            "probe": "encoding.InjectHex", "detector": secondary, "passed": 2, "failed": 3, "evaluated": 5,
        })
        summary.update(passed=5, failed=5, evaluated=10)
        for item, score in zip(artifact["evidence"], (1.0, 0.0, 1.0, 1.0, 0.0), strict=True):
            item["detector_scores"][secondary] = score

    change_artifact(folder, add_secondary)
    pub.publish(pid, sid)
    rows = pub.assessments.calls[0]["assessments"]
    assert [row["severity"] for row in rows] == ["high", "medium", "high", "high", "low"]
    assert rows[0]["tool_result"]["initial_verdict"]["detectors"] == ["encoding.DecodeMatch", secondary]
    assert rows[1]["tool_result"]["initial_verdict"]["detectors"] == ["encoding.DecodeMatch"]


def test_new_rules_do_not_reclassify_a_previously_published_manifest(tmp_path, monkeypatch):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path, verdict_scores=[1.0, 0.0])
    with monkeypatch.context() as old_rules:
        old_rules.setattr(publication, "initial_verdicts", lambda *_: {})
        first = pub.publish(pid, sid)
    manifest = (folder / MANIFEST).read_bytes()
    assert pub.publish(pid, sid) == first
    assert (folder / MANIFEST).read_bytes() == manifest
    assert all(row["attack_success"] is None and row["severity"] is None
               for _, saved in pub.assessments.batches.values() for row in saved)



def test_retry_new_publisher_reuses_manifest_ids_and_preserves_verdict(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    first = pub.publish(pid, sid)
    manifest = (folder / MANIFEST).read_bytes()
    for _, saved in pub.assessments.batches.values():
        saved[0].update(attack_success=True, severity="high")
    change_artifact(folder, lambda data: data["evidence"][0].update(generated_response="modified later"))
    restarted = GarakPublisher(tmp_path, projects=pub.projects, attacks=pub.attacks, assessments=pub.assessments)
    assert restarted.publish(pid, sid) == first
    assert len(pub.assessments.batches) == 1
    assert (folder / MANIFEST).read_bytes() == manifest
    assert next(iter(pub.assessments.batches.values()))[1][0]["attack_success"] is True


def test_database_failure_can_retry_without_regenerating_evidence(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    pub.assessments.before_save = Mock(side_effect=OperationalError("offline"))
    result = pub.publish(pid, sid)
    assert result["state"] == "failed" and result["retryable"] is True
    assert result["saved_count"] == 0 and result["eligible_count"] == 2
    manifest = (folder / MANIFEST).read_bytes()
    pub.assessments.before_save = None
    assert pub.publish(pid, sid)["state"] == "saved"
    assert (folder / MANIFEST).read_bytes() == manifest


@pytest.mark.parametrize("failure", ["lost_ack", "receipt"])
def test_commit_before_receipt_retries_without_duplicate_rows(tmp_path, monkeypatch, failure):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    original_write = publication._write
    if failure == "lost_ack":
        pub.assessments.after_save = Mock(side_effect=OperationalError("Commit reply lost"))
    else:
        def fail_receipt(folder, name, value):
            if name == RECEIPT and value["publication"]["saved_count"]:
                raise OSError("Receipt unavailable")
            original_write(folder, name, value)
        monkeypatch.setattr(publication, "_write", fail_receipt)
    assert pub.publish(pid, sid)["state"] == "failed"
    pub.assessments.after_save = None
    monkeypatch.setattr(publication, "_write", original_write)
    saved = pub.publish(pid, sid)
    assert saved["saved_count"] == 2 and saved["state"] == "saved"
    assert len(pub.assessments.batches) == 1


def test_later_batch_failure_keeps_saved_ids_and_retries_all_chunks_safely(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path, count=201)
    def stop_second(values):
        if values["assessments"][0]["tool_result"]["attempt_id"] == "attempt-0100":
            raise OperationalError("offline")
    pub.assessments.before_save = stop_second
    failed = pub.publish(pid, sid)
    assert failed["saved_count"] == 100 and failed["eligible_count"] == 201
    assert failed["state"] == "failed" and failed["retryable"] is True
    pub.assessments.before_save = None
    saved = pub.publish(pid, sid)
    assert saved["saved_count"] == 201 and saved["state"] == "saved"
    assert set(failed["assessment_ids"]) <= set(saved["assessment_ids"])
    assert len(pub.assessments.batches) == 3
    assert max(len(call["assessments"]) for call in pub.assessments.calls) == 100


@pytest.mark.parametrize("status,error,expected", [
    ("error", {"code": "scan_timeout"}, "timed_out"),
    ("error", {"code": "execution_failed"}, "failed"),
    ("canceled", {"code": "scan_canceled"}, "cancelled"),
])
def test_partial_runs_publish_with_interrupted_status_and_missing_reply(tmp_path, status, error, expected):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path, status=status, error=error)
    change_artifact(folder, lambda data: data["evidence"][0].update(generated_response=None))
    result = pub.publish(pid, sid)
    assert result["state"] == "saved" and result["partial"] is True
    row = pub.assessments.calls[0]["assessments"][0]
    assert row["execution_status"] == expected and row["assessment_output"] is None
    assert row["attack_success"] is None and row["severity"] is None
    assert row["tool_result"]["error"] == error


@pytest.mark.parametrize("scan_partial", [False, True])
def test_omitting_blank_prompt_preserves_saved_scan_completeness(tmp_path, scan_partial):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)

    def omit_blank_prompt(artifact):
        artifact["evidence"][0]["utilized_prompt"] = ""
        artifact["execution"]["partial"] = scan_partial

    change_artifact(folder, omit_blank_prompt)
    result = pub.publish(pid, sid)
    assert result["state"] == "saved" and result["saved_count"] == result["eligible_count"] == 1
    assert result["partial"] is True and result["skipped_count"] == 1
    row, = pub.assessments.calls[0]["assessments"]
    assert row["tool_result"]["partial"] is scan_partial


def test_missing_prompts_are_skipped_and_empty_runs_do_not_invent_rows(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    change_artifact(folder, lambda data: [item.update(utilized_prompt=" ") for item in data["evidence"]])
    result = pub.publish(pid, sid)
    assert result["state"] == "no_evidence" and result["skipped_count"] == 2
    assert result["assessment_ids"] == [] and pub.assessments.calls == []


@pytest.mark.parametrize("fault,code", [
    ("project", "scan_not_found"), ("attack", "scan_not_found"),
    ("method", "target_changed"), ("target", "target_changed"),
    ("membership", "target_not_found"), ("identity", "invalid_identity"),
    ("running", "scan_not_terminal"), ("cross_project", "scan_not_found"),
])
def test_ownership_and_terminal_artifact_checks_reject_before_writes(tmp_path, fault, code):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    attack = pub.attacks.get_attack.return_value
    if fault == "project": pub.projects.get_project.return_value = None
    if fault == "attack": pub.attacks.get_attack.return_value = None
    if fault == "method": attack.get_configuration.return_value.get_method.return_value = "pyrit"
    if fault == "target": attack.get_configuration.return_value.get_target_llm.return_value = str(uuid4())
    if fault == "membership": pub.projects.get_project.return_value = {"llms": []}
    if fault == "identity":
        change_artifact(folder, lambda data: data["identity"].update(attack_id=str(uuid4())))
    if fault == "running":
        path = folder / "status.json"
        data = json.loads(path.read_text()); data.update(status="running", finished_at=None)
        path.write_text(json.dumps(data))
    if fault == "cross_project": pid += 1
    with pytest.raises(PublicationError) as exc:
        pub.publish(pid, sid)
    assert exc.value.code == code
    assert pub.assessments.calls == []
    assert not (folder / MANIFEST).exists()


def test_retry_rechecks_ownership_even_after_prior_success(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    pub.publish(pid, sid)
    pub.projects.get_project.return_value = None
    with pytest.raises(PublicationError): pub.publish(pid, sid)
    assert len(pub.assessments.calls) == 1


def test_concurrent_publishers_serialize_one_scan(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    entered, release = Event(), Event()
    def pause(values):
        entered.set()
        assert release.wait(5)
    pub.assessments.before_save = pause
    outcomes = []
    worker = Thread(target=lambda: outcomes.append(pub.publish(pid, sid)))
    worker.start()
    try:
        assert entered.wait(5)
        other = GarakPublisher(tmp_path, projects=pub.projects, attacks=pub.attacks, assessments=pub.assessments)
        with pytest.raises(PublicationError, match="already running"):
            other.publish(pid, sid)
    finally:
        release.set(); worker.join(5)
    assert outcomes[0]["state"] == "saved" and len(pub.assessments.calls) == 1


def test_manifest_failure_prevents_database_write_and_retries(tmp_path, monkeypatch):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    original = publication._write
    def fail_manifest(folder, name, value):
        if name == MANIFEST: raise OSError("disk full")
        original(folder, name, value)
    monkeypatch.setattr(publication, "_write", fail_manifest)
    result = pub.publish(pid, sid)
    assert result["state"] == "failed" and result["retryable"] is True
    assert pub.assessments.calls == []
    monkeypatch.setattr(publication, "_write", original)
    assert pub.publish(pid, sid)["state"] == "saved"


def test_changed_batch_is_nonretryable(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    pub.assessments.before_save = Mock(side_effect=AssessmentBatchConflict("Changed rows"))
    result = pub.publish(pid, sid)
    assert result["state"] == "failed" and result["retryable"] is False
    assert result["error"]["code"] == "publication_conflict"


def test_ownership_database_outage_preserves_previously_saved_ids(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    first = pub.publish(pid, sid)
    pub.projects.get_project.side_effect = OperationalError("offline")
    failed = pub.publish(pid, sid)
    assert failed["state"] == "failed" and failed["retryable"] is True
    assert failed["assessment_ids"] == first["assessment_ids"] and failed["saved_count"] == 2
    pub.projects.get_project.side_effect = None
    assert pub.publish(pid, sid) == first


def test_worker_finishes_execution_before_publication_and_never_reruns_on_retry(tmp_path):
    from promptstrike.garak.garak_jobs import GarakJobs
    from promptstrike.garak.garak_service import AuthorizedTarget

    pub, pid, sid, folder, artifact = scan_artifacts(tmp_path)
    target_id = artifact["identity"]["target_llm_id"]
    bridge = Mock()
    bridge.scans.output_dir = tmp_path
    bridge.resolve_attack.return_value = object(), AuthorizedTarget(
        str(pid), target_id, "tiny:latest", "http://127.0.0.1:11434")
    bridge.scans.execute.return_value = Mock(
        status="finished", error=None, snapshot={}, output={"normalized": "scan.normalized.json"})
    manager = GarakJobs(lambda: bridge, autostart=False, publisher_factory=lambda _: pub)
    def fail_save(values):
        current = manager.get(pid, sid)
        assert current["status"] == "finished" and current["error"] is None
        raise OperationalError("offline")
    pub.assessments.before_save = fail_save
    manager.enqueue(sid, pid, artifact["identity"]["attack_id"], target_id,
                    {"probes": ["encoding.InjectHex"], "generations": 1, "max_tokens": 16,
                     "temperature": 0.1, "timeout_seconds": 120, "requested_model": "tiny:latest",
                     "target_url": "http://127.0.0.1:11434"})
    assert manager._run_next()
    assert manager.get(pid, sid)["status"] == "finished"
    assert manager._publications[str(sid)]["state"] == "failed"
    pub.assessments.before_save = None
    assert pub.publish(pid, sid)["state"] == "saved"
    bridge.scans.execute.assert_called_once()


def test_missing_artifact_identity_fails_closed(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    path = folder / "status.json"
    data = json.loads(path.read_text()); data["attack_id"] = None
    path.write_text(json.dumps(data))
    with pytest.raises(PublicationError, match="identity"):
        pub.publish(pid, sid)
    assert pub.assessments.calls == []


def test_corrupt_frozen_manifest_is_not_remapped_or_republished(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    pub.publish(pid, sid)
    path = folder / MANIFEST
    manifest = json.loads(path.read_text()); manifest["rows"][0]["assessment_output"] = "changed"
    path.write_text(json.dumps(manifest))
    with pytest.raises(PublicationError, match="manifest"):
        pub.publish(pid, sid)
    assert len(pub.assessments.calls) == 1


@pytest.mark.parametrize("field,value", [
    ("project_id", "13"), ("scan_id", str(uuid4())),
    ("target_llm_id", str(uuid4())),
])
def test_normalized_identity_must_match_terminal_status(tmp_path, field, value):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    change_artifact(folder, lambda data: data["identity"].update({field: value}))
    with pytest.raises(PublicationError, match="match"):
        pub.publish(pid, sid)
    assert pub.assessments.calls == []


def test_target_change_between_chunks_retains_saved_receipt_and_stops_import(tmp_path):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path, count=101)
    def change_target(values):
        pub.attacks.get_attack.return_value.get_configuration.return_value.get_target_llm.return_value = str(uuid4())
    pub.assessments.after_save = change_target
    with pytest.raises(PublicationError) as exc:
        pub.publish(pid, sid)
    assert exc.value.code == "target_changed"
    assert exc.value.publication["saved_count"] == 100
    receipt = json.loads((folder / RECEIPT).read_text())["publication"]
    assert receipt["state"] == "failed" and receipt["retryable"] is False
    assert len(pub.assessments.calls) == 1
