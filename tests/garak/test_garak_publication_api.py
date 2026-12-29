"""Additive publication HTTP contract, including terminal artifacts after restart."""

import json
from threading import Event, Thread
from unittest.mock import Mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import OperationalError
import pytest

from promptstrike.api.assessment_repository import AssessmentBatchConflict
from promptstrike.garak import garak_routes
from promptstrike.garak.garak_jobs import GarakJobs
from promptstrike.garak.garak_publication import MANIFEST, RECEIPT

from .test_garak_publication import scan_artifacts


TOKEN = {"X-PromptStrike-Operator-Token": "test-operator"}


@pytest.fixture
def api(tmp_path, monkeypatch):
    pub, pid, sid, folder, artifact = scan_artifacts(tmp_path)
    manager = GarakJobs(lambda: None, autostart=False)
    monkeypatch.setattr(garak_routes, "jobs", lambda: manager)
    monkeypatch.setattr(garak_routes, "publisher", lambda: pub)
    monkeypatch.setattr(garak_routes, "require_project", lambda pid: None)
    monkeypatch.setenv("PROMPTSTRIKE_OPERATOR_TOKEN", "test-operator")
    app = FastAPI()
    app.include_router(garak_routes.router)
    return TestClient(app), pub, pid, sid, folder, artifact, manager


def path(pid, sid):
    return f"/api/projects/{pid}/garak/scans/{sid}"


def add_job(manager, pid, sid, artifact):
    return manager.enqueue(sid, pid, artifact["identity"]["attack_id"],
                           artifact["identity"]["target_llm_id"], {})


def files(folder):
    return {file.name: file.read_bytes() for file in folder.iterdir() if file.is_file()}


def test_scan_status_history_and_cancel_include_independent_publication(api):
    c, pub, pid, sid, folder, artifact, manager = api
    queued = add_job(manager, pid, sid, artifact)
    assert queued["publication"]["state"] == "not_ready"
    status = c.get(path(pid, sid)).json()
    assert status["status"] == "queued" and status["publication"]["state"] == "not_ready"
    assert c.get(f"/api/projects/{pid}/garak/scans").json()["items"] == [queued]
    snapshot = c.get(path(pid, sid) + "/publication").json()
    assert snapshot == {"project_id": str(pid), "scan_id": str(sid), "publication": queued["publication"]}
    blocked = c.post(path(pid, sid) + "/publication/retry", headers=TOKEN)
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "scan_not_terminal"
    canceled = c.post(path(pid, sid) + "/cancel").json()
    assert canceled["status"] == "canceled" and canceled["publication"]["state"] == "no_evidence"
    assert c.post(path(pid, sid) + "/publication/retry", headers=TOKEN).json()["publication"]["state"] == "no_evidence"
    assert pub.assessments.calls == []


def test_get_before_publication_is_read_only_and_does_not_restore_jobs(api):
    c, pub, pid, sid, folder, _, manager = api
    before = files(folder)
    response = c.get(path(pid, sid) + "/publication")
    assert response.status_code == 200
    state = response.json()["publication"]
    assert state["state"] == "failed" and state["retryable"] is True
    assert state["error"]["code"] == "publication_not_recorded"
    assert files(folder) == before
    assert manager.list(pid) == [] and manager._thread is None
    assert pub.assessments.calls == []


def test_retry_after_restart_returns_saved_ids_without_recreating_scan(api):
    c, pub, pid, sid, folder, _, manager = api
    initial = pub.publish(pid, sid)
    before = files(folder)
    assert c.get(path(pid, sid)).status_code == 404
    assert c.get(path(pid, sid) + "/publication").json()["publication"] == initial
    assert files(folder) == before
    calls = len(pub.assessments.calls)
    for _ in range(2):
        retried = c.post(path(pid, sid) + "/publication/retry", headers=TOKEN, json={})
        assert retried.status_code == 200 and retried.json()["publication"] == initial
    assert len(pub.assessments.calls) == calls
    assert manager.list(pid) == [] and manager._thread is None


def test_failed_save_returns_503_with_ids_then_retries_without_inference(api):
    c, pub, pid, sid, folder, artifact, manager = api
    add_job(manager, pid, sid, artifact)
    manager._jobs[str(sid)]["status"] = "running"
    manager.finish(str(sid), "finished", {}, None)
    pub.assessments.before_save = Mock(side_effect=OperationalError("offline"))
    failed = c.post(path(pid, sid) + "/publication/retry", headers=TOKEN)
    assert failed.status_code == 503
    state = failed.json()["detail"]["publication"]
    assert state["state"] == "failed" and state["retryable"] is True and state["eligible_count"] == 2
    scan = c.get(path(pid, sid)).json()
    assert scan["status"] == "finished" and scan["error"] is None and scan["publication"] == state
    assert c.get(path(pid, sid) + "/publication").json()["publication"] == state
    pub.assessments.before_save = None
    success = c.post(path(pid, sid) + "/publication/retry", headers=TOKEN)
    assert success.status_code == 200
    saved = success.json()["publication"]
    assert saved["saved_count"] == 2 and len(saved["assessment_ids"]) == 2
    assert c.get(path(pid, sid)).json()["publication"] == saved
    assert c.get(f"/api/projects/{pid}/garak/scans").json()["items"][0]["publication"] == saved


def test_interrupted_publication_receipt_is_retryable_without_writing_on_get(api):
    c, pub, pid, sid, folder, _, manager = api
    saved = pub.publish(pid, sid)
    receipt = json.loads((folder / RECEIPT).read_text())
    receipt["publication"]["state"] = "publishing"
    (folder / RECEIPT).write_text(json.dumps(receipt))
    before = files(folder)
    state = c.get(path(pid, sid) + "/publication").json()["publication"]
    assert state["state"] == "failed" and state["retryable"] is True
    assert state["error"]["code"] == "publication_interrupted"
    assert state["assessment_ids"] == saved["assessment_ids"] and files(folder) == before
    response = c.post(path(pid, sid) + "/publication/retry", headers=TOKEN)
    assert response.status_code == 200 and response.json()["publication"] == saved
    assert len(pub.assessments.batches) == 1 and manager.list(pid) == []


@pytest.mark.parametrize("headers,status", [({}, 403),
    ({"X-PromptStrike-Operator-Token": "incorrect"}, 403), (TOKEN, 503)])
def test_retry_operator_gate_precedes_publication(api, monkeypatch, headers, status):
    c, pub, pid, sid, _, _, _ = api
    if status == 503:
        monkeypatch.delenv("PROMPTSTRIKE_OPERATOR_TOKEN")
    assert c.post(path(pid, sid) + "/publication/retry", headers=headers).status_code == status
    assert pub.assessments.calls == []


@pytest.mark.parametrize("body", [{"evidence": []}, {"path": "/tmp/arbitrary"}, {"project_id": 99}])
def test_retry_does_not_accept_client_evidence_or_paths(api, body):
    c, pub, pid, sid, _, _, _ = api
    assert c.post(path(pid, sid) + "/publication/retry", headers=TOKEN, json=body).status_code == 422
    assert pub.assessments.calls == []


def test_cross_project_and_missing_scans_do_not_disclose_saved_ids(api):
    c, pub, pid, sid, _, _, _ = api
    pub.publish(pid, sid)
    for target in (path(pid + 1, sid), path(pid, uuid4())):
        for response in (c.get(target + "/publication"), c.post(target + "/publication/retry", headers=TOKEN)):
            assert response.status_code == 404
            assert "assessment_ids" not in response.text


@pytest.mark.parametrize("project,scan", [(0, str(uuid4())), (-1, str(uuid4())),
                                        (9223372036854775808, str(uuid4())), (12, "invalid")])
def test_invalid_identifiers_are_rejected_before_storage(api, project, scan):
    c, pub, _, _, _, _, _ = api
    assert c.get(path(project, scan) + "/publication").status_code == 422
    assert c.post(path(project, scan) + "/publication/retry", headers=TOKEN).status_code == 422
    assert pub.assessments.calls == []


def test_nonretryable_conflict_is_clear_and_does_not_repeat_writes(api):
    c, pub, pid, sid, _, _, _ = api
    pub.assessments.before_save = Mock(side_effect=AssessmentBatchConflict("changed"))
    pub.publish(pid, sid)
    calls = len(pub.assessments.calls)
    state = c.get(path(pid, sid) + "/publication").json()["publication"]
    assert state["state"] == "failed" and state["retryable"] is False
    response = c.post(path(pid, sid) + "/publication/retry", headers=TOKEN)
    assert response.status_code == 409 and response.json()["detail"]["publication"] == state
    assert len(pub.assessments.calls) == calls


@pytest.mark.parametrize("fault,expected", [("running", 409), ("identity", 409),
                                          ("missing", 404), ("corrupt", 409), ("ownership", 404)])
def test_artifact_fallback_fails_closed(api, fault, expected):
    c, pub, pid, sid, folder, _, _ = api
    if fault == "missing":
        (folder / "status.json").unlink()
    elif fault == "corrupt":
        (folder / "status.json").write_text("{")
    elif fault == "ownership":
        pub.projects.get_project.return_value = None
    else:
        data = json.loads((folder / "status.json").read_text())
        if fault == "running": data.update(status="running", finished_at=None)
        else: data["attack_id"] = None
        (folder / "status.json").write_text(json.dumps(data))
    assert c.get(path(pid, sid) + "/publication").status_code == expected
    assert c.post(path(pid, sid) + "/publication/retry", headers=TOKEN).status_code == expected
    assert pub.assessments.calls == []


def test_storage_unavailable_on_artifact_ownership_check_returns_503(api):
    c, pub, pid, sid, _, _, _ = api
    pub.projects.get_project.side_effect = OperationalError("not for clients")
    response = c.get(path(pid, sid) + "/publication")
    assert response.status_code == 503 and "not for clients" not in response.text
    assert response.json()["detail"]["publication"]["retryable"] is True
    assert c.post(path(pid, sid) + "/publication/retry", headers=TOKEN).status_code == 503


def test_concurrent_retry_returns_conflict_while_get_shows_publishing(api):
    c, pub, pid, sid, folder, _, _ = api
    entered, release = Event(), Event()
    def pause(values):
        entered.set()
        assert release.wait(5)
    pub.assessments.before_save = pause
    responses = []
    worker = Thread(target=lambda: responses.append(c.post(path(pid, sid) + "/publication/retry", headers=TOKEN)))
    worker.start()
    try:
        assert entered.wait(5)
        state = c.get(path(pid, sid) + "/publication").json()["publication"]
        assert state["state"] == "publishing"
        other = c.post(path(pid, sid) + "/publication/retry", headers=TOKEN)
        assert other.status_code == 409 and other.json()["detail"]["code"] == "publication_busy"
        assert other.json()["detail"]["publication"]["state"] == "publishing"
    finally:
        release.set(); worker.join(5)
    assert responses[0].status_code == 200 and len(pub.assessments.batches) == 1


def test_partial_scan_can_be_saved_independently_of_execution_error(api):
    c, pub, pid, sid, folder, _, _ = api
    for name in ("status.json", "scan.normalized.json"):
        data = json.loads((folder / name).read_text())
        execution = data if name == "status.json" else data["execution"]
        execution.update(status="error", error={"code": "scan_timeout"})
        if name != "status.json": execution["partial"] = True
        (folder / name).write_text(json.dumps(data))
    response = c.post(path(pid, sid) + "/publication/retry", headers=TOKEN)
    assert response.status_code == 200
    state = response.json()["publication"]
    assert state["state"] == "saved" and state["partial"] is True and state["error"] is None
    assert all(row["execution_status"] == "timed_out" for row in pub.assessments.calls[0]["assessments"])


def test_openapi_exposes_publication_fields_and_retry_auth_header(api):
    c, _, _, _, _, _, _ = api
    spec = c.get("/openapi.json").json()
    route = "/api/projects/{project_id}/garak/scans/{scan_id}/publication"
    assert spec["paths"][route]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("PublicationResponse")
    fields = spec["components"]["schemas"]["PublicationOutput"]["properties"]
    assert set(fields) == {"state", "partial", "eligible_count", "saved_count", "skipped_count",
                           "assessment_ids", "retryable", "error"}
    assert any(param["name"] == "x-promptstrike-operator-token" and param["in"] == "header"
               for param in spec["paths"][route + "/retry"]["post"]["parameters"])


def test_empty_terminal_evidence_reports_no_evidence_without_assessment_rows(api):
    c, pub, pid, sid, folder, _, _ = api
    data = json.loads((folder / "scan.normalized.json").read_text())
    data["evidence"] = []
    (folder / "scan.normalized.json").write_text(json.dumps(data))
    response = c.post(path(pid, sid) + "/publication/retry", headers=TOKEN)
    assert response.status_code == 200
    state = response.json()["publication"]
    assert state["state"] == "no_evidence" and state["saved_count"] == 0 and state["assessment_ids"] == []
    assert pub.assessments.calls == []


def test_corrupt_receipt_error_metadata_returns_409_instead_of_invalid_response(api):
    c, pub, pid, sid, folder, _, _ = api
    pub.publish(pid, sid)
    receipt = json.loads((folder / RECEIPT).read_text())
    receipt["publication"]["error"] = "invalid error"
    (folder / RECEIPT).write_text(json.dumps(receipt))
    assert c.get(path(pid, sid) + "/publication").status_code == 409
    assert c.post(path(pid, sid) + "/publication/retry", headers=TOKEN).status_code == 409
