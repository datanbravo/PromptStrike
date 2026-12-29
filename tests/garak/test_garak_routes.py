"""HTTP contract for queued Garak scans, without a database or live model."""

import json
from unittest.mock import Mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from promptstrike.garak.garak_connections import ConnectionInfo
from promptstrike.garak import garak_routes
from promptstrike.garak.garak_service import GarakError, GarakService
from .runtime_fixture import CATALOG, RUNTIME


@pytest.fixture
def client(monkeypatch, tmp_path):
    app = FastAPI()
    app.include_router(garak_routes.router)
    b, repository = Mock(), Mock()
    attack_id, target_id = uuid4(), uuid4()
    b.projects.get_project.return_value = {"project_id": 12}
    b.scans = GarakService(tmp_path)
    monkeypatch.setattr(b.scans, "runtime_defaults", lambda: RUNTIME.copy())
    monkeypatch.setattr(b.scans, "probe_catalog", lambda: CATALOG)
    monkeypatch.setattr(b.scans, "connection_info", lambda target, key=None: ConnectionInfo("ollama", target.base_url, ("tiny:latest",)))
    attack = Mock()
    attack.get_configuration.return_value.get_execution_parameters.return_value = {"max_tokens": 16}
    b.resolve_attack.return_value = (attack, Mock(target_id=str(target_id), model="tiny:latest",
                                                  base_url="http://127.0.0.1:11434"))
    rows = {}

    def enqueue(scan_id, project_id, saved_attack, saved_target, configuration):
        row = {"scan_id": str(scan_id), "project_id": str(project_id),
               "attack_id": str(saved_attack), "target_llm_id": str(saved_target),
               "status": "queued", "configuration": configuration, "progress": {"percent": None},
               "summary": {}, "error": None, "started_at": None, "finished_at": None}
        rows[str(scan_id)] = row
        return row

    repository.enqueue.side_effect = enqueue
    repository.get.side_effect = lambda pid, sid: rows.get(str(sid)) if str(pid) == "12" else None
    repository.list.side_effect = lambda pid, limit, offset: list(rows.values())[offset:offset + limit]
    def cancel(pid, sid):
        row = repository.get(pid, sid)
        if row and row["status"] == "queued":
            row["status"] = "canceled"
        return row
    repository.cancel.side_effect = cancel
    monkeypatch.setattr(garak_routes, "bridge", lambda: b)
    monkeypatch.setattr(garak_routes, "jobs", lambda: repository)
    monkeypatch.setattr(garak_routes, "require_project", lambda pid: None)
    monkeypatch.setenv("GARAK_OUTPUT_DIR", str(tmp_path))
    return TestClient(app), b, repository, rows, attack_id, target_id, tmp_path


def test_submit_is_responsive_and_project_scoped(client):
    c, b, repository, rows, attack_id, target_id, folder = client
    response = c.post("/api/projects/12/garak/scans", json={"attack_id": str(attack_id)})
    assert response.status_code == 202
    job = response.json()
    assert job["status"] == "queued" and job["target_llm_id"] == str(target_id)
    assert response.headers["location"].endswith("/garak/scans/" + job["scan_id"])
    repository.enqueue.assert_called_once()
    assert job["configuration"]["max_tokens"] == 16
    assert job['configuration']['probes'] == ['encoding.InjectBase64']
    assert c.get(response.headers["location"]).json() == job
    assert c.get("/api/projects/13/garak/scans/" + job["scan_id"]).status_code == 404
    assert c.get("/api/projects/13/garak/scans/" + job["scan_id"] + "/results").status_code == 404
    assert c.get("/api/projects/12/garak/scans").json()["items"] == [job]
    empty = c.get(response.headers["location"] + "/results").json()
    assert empty["execution"]["partial"] is True and empty["evidence"] == []
    artifact = folder / uuid4_from(job["scan_id"]) / "scan.normalized.json"
    artifact.parent.mkdir()
    empty['execution'].update(status='finished', partial=False)
    empty['evidence'] = [{'id': 'saved', 'attempt_id': 'fixture', 'output_index': 0,
                          'utilized_prompt': 'prompt', 'generated_response': 'reply', 'detector_scores': {}}]
    artifact.write_text(json.dumps(empty))
    assert c.get(response.headers["location"] + "/results").json()["evidence"][0]["id"] == "saved"


def test_catalog_expansion_accepts_more_than_three_exact_selected_probes(client):
    c, _, repository, _, attack_id, _, _ = client
    names = [row['id'] for row in CATALOG['probes']]
    response = c.post('/api/projects/12/garak/scans', json={'attack_id': str(attack_id), 'probes': names})
    assert response.status_code == 202 and response.json()['configuration']['probes'] == names
    repository.enqueue.assert_called_once()


@pytest.mark.parametrize('unavailable', [False, True])
def test_unknown_and_unavailable_probes_do_not_enqueue_or_check_models(client, monkeypatch, unavailable):
    c, b, repository, _, attack_id, _, _ = client
    b.scans.connection_info = Mock()
    catalog = {'probes': [{'id': 'custom.Probe', 'compatible': True, 'prerequisites': [
        {'name': 'missing_asset', 'available': False, 'scope': 'primary'}]}]} if unavailable else {'probes': []}
    monkeypatch.setattr(b.scans, 'probe_catalog', lambda: catalog)
    response = c.post('/api/projects/12/garak/scans', json={'attack_id': str(attack_id), 'probes': ['custom.Probe']})
    assert response.status_code == (409 if unavailable else 400)
    assert response.json()['detail']['code'] == ('probe_unavailable' if unavailable else 'invalid_probe')
    repository.enqueue.assert_not_called()
    b.scans.connection_info.assert_not_called()


def uuid4_from(value):
    from uuid import UUID
    return UUID(value).hex


def test_cancel_is_idempotent_and_history_is_paginated(client):
    c, _, _, _, attack_id, _, _ = client
    root = "/api/projects/12/garak/scans"
    first = c.post(root, json={"attack_id": str(attack_id)}).json()
    second = c.post(root, json={"attack_id": str(attack_id)}).json()
    assert c.get(root + "?limit=1&offset=1").json()["items"] == [second]
    path = root + "/" + first["scan_id"] + "/cancel"
    assert c.post(path).json()["status"] == "canceled"
    assert c.post(path).json()["status"] == "canceled"
    assert c.post(root + "/" + str(uuid4()) + "/cancel").status_code == 404


@pytest.mark.parametrize("project_id", ["0", "-1", "9223372036854775808", str(uuid4())])
def test_invalid_project_id_never_reaches_repository(client, project_id):
    c, b, repository, _, attack_id, _, _ = client
    root = f"/api/projects/{project_id}/garak"
    assert c.get(root + "/probes").status_code == 422
    assert c.post(root + "/scans", json={"attack_id": str(attack_id)}).status_code == 422
    assert c.get(root + "/scans/" + str(uuid4())).status_code == 422
    repository.enqueue.assert_not_called()


@pytest.mark.parametrize("body", [
    {"attack_id": "bad"}, {"attack_id": str(uuid4()), "generations": True},
    {"attack_id": str(uuid4()), "target_id": str(uuid4())},
    {"attack_id": str(uuid4()), "ollama_num_threads": 8},
])
def test_invalid_body_rejected_before_enqueue(client, body):
    c, _, repository, _, _, _, _ = client
    assert c.post("/api/projects/12/garak/scans", json=body).status_code == 422
    repository.enqueue.assert_not_called()


@pytest.mark.parametrize("code,status", [
    ("attack_not_found", 404), ("endpoint_not_approved", 403),
    ("invalid_attack", 409), ("model_unavailable", 409),
])
def test_preflight_rejection(client, code, status):
    c, b, repository, _, attack_id, _, _ = client
    b.resolve_attack.side_effect = GarakError(code, "test")
    assert c.post("/api/projects/12/garak/scans", json={"attack_id": str(attack_id)}).status_code == status
    repository.enqueue.assert_not_called()


def test_probe_catalog_includes_effective_limits(client):
    c, b, _, _, _, _, _ = client
    response = c.get("/api/projects/12/garak/probes")
    assert response.json()["limits"]["prompt_cap"] == 256
    assert response.json()["limits"]["ollama_num_threads"] == 1
    assert response.json()["profiles"]["diagnostic"]["limits"]["prompt_cap"] == 3
    b.projects.get_project.return_value = None
    assert c.get("/api/projects/12/garak/probes").status_code == 404


def test_standard_submission_inherits_defaults_and_saved_attack_tokens(client):
    c, _, _, _, attack_id, _, _ = client
    response = c.post('/api/projects/12/garak/scans', json={'attack_id': str(attack_id),
        'generations': None, 'max_tokens': None, 'temperature': None, 'timeout_seconds': None})
    assert response.status_code == 202
    config = response.json()['configuration']
    assert config['profile'] == 'standard' and config['generations'] == 5
    assert config['max_tokens'] == 16 and config['temperature'] is None and config['timeout_seconds'] is None
    assert config['prompt_cap'] == 256 and config['extended_detectors'] is True
    assert config['inference']['setting_sources']['max_tokens'] == 'saved_attack'


def test_standard_explicit_settings_override_saved_attack_without_old_ceilings(client):
    c, _, _, _, attack_id, _, _ = client
    response = c.post('/api/projects/12/garak/scans', json={'attack_id': str(attack_id),
        'generations': 6, 'max_tokens': 4096, 'temperature': 3, 'timeout_seconds': 3600})
    assert response.status_code == 202
    config = response.json()['configuration']
    assert config['max_tokens'] == 4096 and config['timeout_seconds'] == 3600 and config['generations'] == 6
    assert config['inference']['setting_sources']['max_tokens'] == 'request'


def test_diagnostic_is_explicit_and_bounded(client):
    c, _, repository, _, attack_id, _, _ = client
    response = c.post('/api/projects/12/garak/scans', json={'attack_id': str(attack_id), 'profile': 'diagnostic'})
    assert response.status_code == 202
    config = response.json()['configuration']
    assert config['generations'] == 1 and config['max_tokens'] == 16 and config['timeout_seconds'] == 120
    assert config['inference']['generator'] == 'rest.RestGenerator' and config['inference']['num_thread'] == 1
    repository.enqueue.reset_mock()
    response = c.post('/api/projects/12/garak/scans', json={'attack_id': str(attack_id), 'profile': 'diagnostic', 'max_tokens': 17})
    assert response.status_code == 400
    repository.enqueue.assert_not_called()


@pytest.mark.parametrize('extra', [{'profile': '../other'}, {'config': '/tmp/config.yaml'},
    {'target_type': 'other'}, {'temperature': True}, {'max_tokens': True}])
def test_profile_inputs_cannot_choose_paths_or_bypass_types(client, extra):
    c, _, repository, _, attack_id, _, _ = client
    assert c.post('/api/projects/12/garak/scans', json={'attack_id': str(attack_id), **extra}).status_code == 422
    repository.enqueue.assert_not_called()


def test_missing_runtime_is_a_service_error_before_enqueue(client, monkeypatch):
    c, b, repository, _, attack_id, _, _ = client
    def missing():
        raise GarakError('garak_unavailable', 'Configured runtime unavailable.')
    monkeypatch.setattr(b.scans, 'runtime_defaults', missing)
    assert c.get('/api/projects/12/garak/probes').status_code == 503
    assert c.post('/api/projects/12/garak/scans', json={'attack_id': str(attack_id)}).status_code == 503
    repository.enqueue.assert_not_called()


def test_temporary_execution_key_is_not_returned_or_frozen_in_configuration(client, monkeypatch):
    c, b, repository, rows, attack_id, _, _ = client
    key = 'per-run-secret'
    monkeypatch.setattr(b.scans, 'connection_info', lambda target, supplied=None:
        ConnectionInfo('openai_chat', 'https://api.example.test/openai/v1', ('tiny:latest',)))
    def enqueue(*args, **options):
        assert options == {'api_key': key}
        return {'scan_id': str(args[0]), 'configuration': args[4]}
    repository.enqueue.side_effect = enqueue
    response = c.post('/api/projects/12/garak/scans', json={'attack_id': str(attack_id), 'api_key': key})
    assert response.status_code == 202
    assert key not in response.text
    config = response.json()['configuration']
    assert config['protocol'] == 'openai_chat' and config['authentication'] is True
    assert config['inference']['num_thread'] is None
    assert config['inference']['endpoint'].endswith('/chat/completions')


@pytest.mark.parametrize('changes', [{'api_key': {'secret': 'do-not-echo-this-key'}},
                                   {'profile': 'do-not-echo-this-key'}])
def test_request_validation_never_echoes_credentials(client, changes):
    c, _, repository, _, attack_id, _, _ = client
    response = c.post('/api/projects/12/garak/scans', json={'attack_id': str(attack_id),
        'api_key': 'do-not-echo-this-key', **changes})
    assert response.status_code == 422
    assert 'do-not-echo-this-key' not in response.text
    repository.enqueue.assert_not_called()
