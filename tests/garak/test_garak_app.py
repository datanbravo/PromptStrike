"""Shared application and asynchronous verifier contract with controlled jobs."""

import io
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from promptstrike.api.attack_repository import AttackRepository
from promptstrike.api.project_manager import ProjectManager
from promptstrike.garak import garak_routes
from promptstrike.garak.garak_app import app
from promptstrike.garak.garak_normalizer import normalize_report
from promptstrike.garak.garak_service import GarakService
from promptstrike.garak.garak_connections import ConnectionInfo
from scripts import verify_garak_live
from .runtime_fixture import CATALOG, RUNTIME


@pytest.fixture
def api(monkeypatch, tmp_path):
    projects, attacks, rows = {}, {}, {}
    monkeypatch.setattr(GarakService, "runtime_defaults", lambda self: RUNTIME.copy())
    monkeypatch.setattr(GarakService, "probe_catalog", lambda self: CATALOG)
    output = tmp_path / "scans"
    monkeypatch.setenv("GARAK_APPROVED_ENDPOINTS", '["http://127.0.0.1:11434"]')
    monkeypatch.setenv("GARAK_PROMPT_CAP", "3")
    monkeypatch.setenv("GARAK_OLLAMA_NUM_THREADS", "1")
    monkeypatch.setenv("GARAK_OUTPUT_DIR", str(output))
    monkeypatch.setattr("promptstrike.app.get_connection", MagicMock())

    def create_project(_self, data):
        project_id = 9007199254740993 + len(projects)
        value = {**data, "project_id": project_id, "created_at": data["start_date"],
                 "llms": [{**item, "llm_id": uuid4(), "connection_status": "unknown"}
                          for item in data.get("llms", [])]}
        projects[project_id] = value
        return value

    def create_attack(_self, attack):
        attack.attack_id = str(uuid4())
        attack.created_at = datetime.now(timezone.utc)
        attacks[(attack.get_project_id(), attack.attack_id)] = attack
        return attack

    monkeypatch.setattr(ProjectManager, "create_project", create_project)
    monkeypatch.setattr(ProjectManager, "get_project", lambda self, pid: projects.get(pid))
    monkeypatch.setattr(ProjectManager, "list_projects", lambda self: list(projects.values()))
    monkeypatch.setattr(ProjectManager, "delete_project", lambda self, pid: projects.pop(pid, None) is not None)
    monkeypatch.setattr(AttackRepository, "create_attack", create_attack)
    monkeypatch.setattr(AttackRepository, "get_attack", lambda self, pid, aid: attacks.get((pid, aid)))
    monkeypatch.setattr(GarakService, 'connection_info',
                        lambda self, target, key=None: ConnectionInfo('ollama', target.base_url, ('tiny:latest',)))

    def test_connection(pid, lid, key):
        row = next(row for row in projects[pid]['llms'] if row['llm_id'] == lid)
        row['connection_status'] = 'connected' if row['model'] == 'tiny:latest' else 'error'
        return {'status': row['connection_status'], 'message': 'Fixture connection check'}

    monkeypatch.setattr('promptstrike.api.llm_routes.test_llm', test_connection)

    class FakeJobs:
        def enqueue(self, scan_id, project_id, attack_id, target_id, configuration):
            sid = str(scan_id)
            row = {"scan_id": sid, "project_id": str(project_id), "attack_id": str(attack_id),
                   "target_llm_id": str(target_id), "status": "finished", "configuration": configuration,
                   "progress": {"attempts": 1, "evaluations": 1, "percent": None},
                   "summary": {"evaluated": 1}, "error": None,
                   "started_at": "2026-10-28T00:00:00Z", "finished_at": "2026-10-28T00:00:01Z"}
            rows[sid] = row
            folder = output / scan_id.hex
            folder.mkdir(parents=True)
            report = normalize_report({"scan_id": scan_id.hex, "project_id": str(project_id),
                "attack_id": str(attack_id), "target_id": str(target_id), "garak_version": "0.17.0",
                "status": "finished", "started_at": row["started_at"], "finished_at": row["finished_at"],
                "inference": configuration["inference"], "error": None,
                "output": {"report": "scan.report.jsonl"}}, [
                {"entry_type": "attempt", "uuid": "fixture-attempt", "probe_classname": configuration["probes"][0],
                 "prompt": {"text": "probe prompt"}, "outputs": [{"text": "model response"}],
                 "detector_results": {"fixture": [0.0]}},
                {"entry_type": "eval", "probe": configuration["probes"][0],
                 "detector": "fixture", "passed": 1, "total_evaluated": 1},
                {"entry_type": "completion"}])
            (folder / "scan.normalized.json").write_text(json.dumps(report), encoding="utf-8")
            return row

        def get(self, pid, sid):
            row = rows.get(str(sid))
            return row if row and row["project_id"] == str(pid) else None

        def list(self, pid, limit, offset):
            return [row for row in rows.values() if row["project_id"] == str(pid)][offset:offset + limit]

    fake_jobs = FakeJobs()
    monkeypatch.setattr(garak_routes, "jobs", lambda: fake_jobs)
    return TestClient(app)


def test_shared_project_and_garak_use_the_same_large_integer_id(api):
    payload = verify_garak_live.project_payload("Shared project", [{
        "name": "Local model", "provider": "Local / Ollama", "model": "tiny:latest",
        "connection_url": "http://127.0.0.1:11434"}])
    project = api.post("/api/projects", json=payload).json()
    assert project["project_id"] == "9007199254740993"
    root = "/api/projects/" + project["project_id"]
    tested = api.post(root + '/llms/' + project['llms'][0]['llm_id'] + '/test', json={})
    assert tested.json()['status'] == 'connected'
    saved = api.post(root + "/attacks", json={"attack_name": "Garak check", "prompt_input": "test",
        "configuration": {"method": "garak", "target_llm_id": project["llms"][0]["llm_id"]}})
    assert saved.status_code == 201
    submitted = api.post(root + "/garak/scans", json={"attack_id": saved.json()["attack_id"]})
    assert submitted.status_code == 202
    scan_id = submitted.json()["scan_id"]
    assert submitted.json()["project_id"] == project["project_id"]
    assert api.get(root + "/garak/scans/" + scan_id).status_code == 200
    assert api.get(root + "/garak/scans/" + scan_id + "/results").json()["evidence"]
    assert api.get("/api/projects/12/garak/scans/" + scan_id).status_code == 404


def test_compatibility_entrypoint_keeps_shared_and_manual_routes(api):
    from backend import phase2_app
    assert phase2_app.app is app
    paths = api.get("/openapi.json").json()["paths"]
    assert {"/api/projects", "/api/projects/{project_id}/attacks", "/api/manual-prompt",
            "/api/projects/{project_id}/garak/probes", "/api/projects/{project_id}/garak/scans",
            "/api/projects/{project_id}/garak/scans/{scan_id}/cancel",
            "/api/projects/{project_id}/garak/scans/{scan_id}/results"} <= paths.keys()


def test_project_database_failure_uses_shared_error_handler(api, monkeypatch):
    monkeypatch.setattr(ProjectManager, "get_project", lambda self, pid: (_ for _ in ()).throw(
        psycopg.OperationalError("private connection diagnostic")))
    response = api.get("/api/projects/12/garak/probes")
    assert response.status_code == 503
    assert "private connection diagnostic" not in response.text


def test_garak_validation_preserves_shared_project_error_contract(api):
    assert api.post("/api/projects", json={}).status_code == 400
    response = api.post("/api/projects/12/garak/scans",
                        json={"attack_id": str(uuid4()), "generations": 0})
    assert response.status_code == 422 and isinstance(response.json()["detail"], list)
    assert api.post("/api/projects/12/garak/scans",
                    json={"attack_id": str(uuid4()), "ollama_num_threads": 8}).status_code == 422


@pytest.mark.parametrize("probe", ["test.Blank", "encoding.InjectBase64", "encoding.InjectHex"])
@pytest.mark.parametrize("mutate_execution", [False, True])
def test_live_verifier_checks_execution_independently_of_publication(api, monkeypatch, tmp_path, probe, capsys, mutate_execution):
    requests = []
    scan_reads = 0
    class LocalTransport:
        def open(self, request, timeout):
            nonlocal scan_reads
            assert "Starting " in capsys.readouterr().out
            payload = json.loads(request.data) if request.data else None
            path = urlsplit(request.full_url).path
            requests.append((path, payload, timeout))
            response = api.request(request.get_method(), path, json=payload)
            raw = response.content
            if request.get_method() == "GET" and "/garak/scans/" in path and not path.endswith("/results") and response.status_code == 200:
                scan_reads += 1
                value = response.json()
                value["publication"] = {"state": "pending" if scan_reads == 1 else "saved"}
                if mutate_execution and scan_reads > 1:
                    value["configuration"]["max_tokens"] += 1
                raw = json.dumps(value).encode()
            body = io.BytesIO(raw)
            body.status = response.status_code
            if response.is_error:
                raise HTTPError(request.full_url, response.status_code, "", {}, body)
            return body
    monkeypatch.setattr(verify_garak_live, "build_opener", lambda *args: LocalTransport())
    options = {} if probe == "test.Blank" else {"probe": probe}
    if mutate_execution:
        with pytest.raises(RuntimeError, match="execution changed"):
            verify_garak_live.verify("http://testserver", "tiny:latest", tmp_path / "evidence", **options)
        return
    summary = verify_garak_live.verify("http://testserver", "tiny:latest", tmp_path / "evidence", **options)
    assert summary["project_id"] == "9007199254740993"
    statuses = {check["name"]: check["http_status"] for check in summary["checks"]}
    assert statuses["missing-model"] == 409
    assert statuses["submitted-scan"] == 202
    assert statuses["scan-status"] == 200
    assert statuses["normalized-results"] == 200
    body, timeout = next((body, timeout) for path, body, timeout in requests
                         if body and body.get("probes") == [probe])
    assert body["generations"] == 1 and body["max_tokens"] == 16 and timeout == 10
    assert summary["prompt_cap"] == 3 and summary["inference"]["num_thread"] == 1


def test_live_verifier_does_not_overwrite_existing_evidence(tmp_path):
    original = tmp_path / "original.json"
    original.write_text("preserved", encoding="utf-8")
    with pytest.raises(FileExistsError):
        verify_garak_live.verify("http://unused", "tiny:latest", tmp_path)
    assert original.read_text(encoding="utf-8") == "preserved"


def test_live_verifier_reports_a_network_timeout(monkeypatch, tmp_path, capsys):
    transport = MagicMock()
    transport.open.side_effect = TimeoutError("controlled timeout")
    monkeypatch.setattr(verify_garak_live, "build_opener", lambda *args: transport)
    with pytest.raises(RuntimeError, match="health: connection failed or timed out"):
        verify_garak_live.verify("http://testserver", "tiny:latest", tmp_path / "evidence")
    assert "Starting health" in capsys.readouterr().out
