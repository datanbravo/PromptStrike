"""Revision-consistent evidence pages and ownership-safe artifact downloads."""
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from promptstrike.garak import garak_routes
from promptstrike.garak.garak_artifacts import ARTIFACTS, ArtifactError, chunks, open_artifact
from promptstrike.garak.garak_reports import write_snapshot
from .test_garak_routes import client
from .test_garak_publication import scan_artifacts


OPERATOR_HEADERS = {'X-PromptStrike-Operator-Token': 'artifact-test-only'}


def test_pages_share_revision_and_restart_when_detector_updates_arrive(client):
    c, _, _, _, attack_id, target_id, root = client
    launch = c.post('/api/projects/12/garak/scans', json={'attack_id': str(attack_id)})
    job = launch.json()
    path = launch.headers['location'] + '/results'
    folder = root / uuid4_from(job['scan_id'])
    folder.mkdir()
    run = {'scan_id': folder.name, 'project_id': '12', 'attack_id': str(attack_id), 'target_id': str(target_id),
           'status': 'running', 'inference': {}, 'output': {}}
    records = [{'entry_type': 'attempt', 'uuid': str(i), 'probe_classname': 'test.Blank',
                'prompt': {'text': f'prompt{i}'}, 'outputs': [{'text': f'reply{i}'}]} for i in range(2)]
    write_snapshot(folder, run, records)
    original = (folder / 'scan.normalized.json').read_bytes()
    first = c.get(path + '?limit=1').json()
    revision = first['snapshot']['revision']
    assert first['page'] == {'offset': 0, 'limit': 1, 'total': 2, 'revision': revision, 'next_offset': 1}
    second = c.get(path + f'?limit=1&offset=1&revision={revision}').json()
    assert second['page']['next_offset'] is None
    assert first['evidence'][0]['id'] != second['evidence'][0]['id']
    assert (folder / 'scan.normalized.json').read_bytes() == original
    records.append(records[0] | {'detector_results': {'fixture': [1.0]}})
    write_snapshot(folder, run, records)
    changed = c.get(path + f'?limit=1&offset=1&revision={revision}')
    assert changed.status_code == 409 and changed.json()['detail']['code'] == 'snapshot_changed'
    latest = c.get(path).json()
    assert latest['snapshot']['evidence_count'] == len(latest['evidence']) == 2
    assert latest['evidence'][0]['id'] == first['evidence'][0]['id']
    assert latest['evidence'][0]['detector_scores'] == {'fixture': 1.0}
    assert c.get(path + '?offset=1').status_code == 400
    assert c.get(path + '?limit=1001').status_code == 422
    assert c.get(path + '?revision=unsafe').status_code == 422
    run['project_id'] = '13'
    write_snapshot(folder, run, records)
    assert c.get(path).status_code == 503


def uuid4_from(value):
    from uuid import UUID
    return UUID(value).hex


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    pub, pid, sid, folder, _ = scan_artifacts(tmp_path)
    app = FastAPI()
    app.include_router(garak_routes.router)
    monkeypatch.setattr(garak_routes, 'publisher', lambda: pub)
    monkeypatch.setattr(garak_routes, 'jobs', lambda: SimpleNamespace(get=lambda *args: None))
    monkeypatch.setenv('PROMPTSTRIKE_OPERATOR_TOKEN', OPERATOR_HEADERS['X-PromptStrike-Operator-Token'])
    return TestClient(app), pub, pid, sid, folder


@pytest.mark.parametrize('key', [*ARTIFACTS, 'unknown-key'])
@pytest.mark.parametrize('configured,token,status', [
    (True, None, 403), (True, 'incorrect-test-token', 403),
    (False, 'artifact-test-only', 503),
])
def test_artifact_authorization_precedes_job_database_and_file_access(
        downloads, monkeypatch, key, configured, token, status):
    client, _, pid, sid, _ = downloads
    if not configured:
        monkeypatch.delenv('PROMPTSTRIKE_OPERATOR_TOKEN')
    blocked = [Mock(side_effect=AssertionError('Unauthorized storage access')) for _ in range(3)]
    for name, function in zip(('jobs', 'publisher', 'open_artifact'), blocked):
        monkeypatch.setattr(garak_routes, name, function)
    headers = {} if token is None else {'X-PromptStrike-Operator-Token': token}
    response = client.get(f'/api/projects/{pid}/garak/scans/{sid}/artifacts/{key}', headers=headers)
    assert response.status_code == status
    assert 'content-disposition' not in response.headers
    assert response.json() == {'detail': 'Operator authorization required' if configured
                               else 'Operator authorization has not been configured'}
    for function in blocked:
        function.assert_not_called()


def test_artifact_token_in_url_does_not_authorize_download(downloads, monkeypatch):
    client, _, pid, sid, _ = downloads
    storage = Mock(side_effect=AssertionError('Unauthorized storage access'))
    monkeypatch.setattr(garak_routes, 'publisher', storage)
    response = client.get(f'/api/projects/{pid}/garak/scans/{sid}/artifacts/report',
                          params=OPERATOR_HEADERS)
    assert response.status_code == 403
    storage.assert_not_called()


def test_artifact_openapi_declares_operator_header(downloads):
    client, _, _, _, _ = downloads
    operation = client.get('/openapi.json').json()['paths'][
        '/api/projects/{project_id}/garak/scans/{scan_id}/artifacts/{artifact_key}']['get']
    assert any(parameter['in'] == 'header' and parameter['name'] == 'x-promptstrike-operator-token'
               for parameter in operation['parameters'])


def test_terminal_downloads_work_after_restart_and_html_is_only_an_attachment(downloads):
    c, _, pid, sid, folder = downloads
    base = f'/api/projects/{pid}/garak/scans/{sid}/artifacts/'
    for key, (name, _) in ARTIFACTS.items():
        path = folder / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'<script>fixture</script>' if key == 'html' else b'exact fixture bytes')
        original = path.read_bytes()
        response = c.get(base + key, headers=OPERATOR_HEADERS)
        assert response.status_code == 200 and response.content == original
        assert response.headers['content-disposition'].startswith('attachment;')
        assert response.headers['x-content-type-options'] == 'nosniff'
        assert response.headers['cache-control'] == 'no-store'
        if key == 'html':
            assert response.headers['content-type'] == 'application/octet-stream'
            assert 'sandbox' in response.headers['content-security-policy']
    assert c.get(base + 'arbitrary-file', headers=OPERATOR_HEADERS).status_code == 404
    assert c.get(f'/api/projects/13/garak/scans/{sid}/artifacts/report', headers=OPERATOR_HEADERS).status_code == 404
    assert c.get(f'/api/projects/{pid}/garak/scans/{uuid4()}/artifacts/report', headers=OPERATOR_HEADERS).status_code == 404


def test_deleted_or_changed_ownership_rejects_downloads(downloads):
    c, pub, pid, sid, _ = downloads
    path = f'/api/projects/{pid}/garak/scans/{sid}/artifacts/report'
    attack = pub.attacks.get_attack.return_value
    attack.get_configuration.return_value.get_target_llm.return_value = str(uuid4())
    assert c.get(path, headers=OPERATOR_HEADERS).status_code == 409
    pub.projects.get_project.return_value = None
    assert c.get(path, headers=OPERATOR_HEADERS).status_code == 404


def test_active_job_can_download_existing_report_but_restart_does_not_recover_it(downloads, monkeypatch):
    c, pub, pid, sid, folder = downloads
    run = json.loads((folder / 'status.json').read_text())
    run.update(status='running', finished_at=None)
    (folder / 'status.json').write_text(json.dumps(run))
    job = {'project_id': str(pid), 'scan_id': str(sid), 'attack_id': run['attack_id'], 'target_llm_id': run['target_id']}
    monkeypatch.setattr(garak_routes, 'jobs', lambda: SimpleNamespace(get=lambda *args: job))
    path = f'/api/projects/{pid}/garak/scans/{sid}/artifacts/report'
    assert c.get(path, headers=OPERATOR_HEADERS).status_code == 200
    monkeypatch.setattr(garak_routes, 'jobs', lambda: SimpleNamespace(get=lambda *args: None))
    assert c.get(path, headers=OPERATOR_HEADERS).status_code == 409


@pytest.mark.skipif(os.name == 'nt', reason='Production Linux symlink/dirfd boundary')
@pytest.mark.parametrize('location', ['file', 'directory', 'scan'])
def test_artifact_symlinks_never_escape_scan_storage(downloads, tmp_path, location):
    c, _, pid, sid, folder = downloads
    secret = tmp_path / 'private'
    secret.write_text('must not be served')
    key = 'stdout'
    if location == 'file':
        (folder / 'stdout.log').symlink_to(secret)
    elif location == 'directory':
        (folder / 'data').symlink_to(tmp_path, target_is_directory=True)
        key = 'scanner_log'
    else:
        original = tmp_path / 'original'
        folder.rename(original)
        folder.symlink_to(original, target_is_directory=True)
    response = c.get(f'/api/projects/{pid}/garak/scans/{sid}/artifacts/{key}', headers=OPERATOR_HEADERS)
    assert response.status_code == 409
    assert 'must not be served' not in response.text


def test_download_uses_open_descriptor_and_original_length(tmp_path):
    sid = uuid4()
    folder = tmp_path / sid.hex
    folder.mkdir()
    path = folder / 'stdout.log'
    path.write_bytes(b'original')
    stream, length, _, _ = open_artifact(tmp_path, sid, 'stdout')
    with path.open('ab') as writer:
        writer.write(b' appended later')
    assert b''.join(chunks(stream, length)) == b'original'
    assert stream.closed


@pytest.mark.skipif(os.name == 'nt', reason='POSIX nonregular file check')
def test_fifo_cannot_block_an_artifact_request(tmp_path):
    sid = uuid4()
    folder = tmp_path / sid.hex
    folder.mkdir()
    os.mkfifo(folder / 'stdout.log')
    with pytest.raises(ArtifactError):
        open_artifact(tmp_path, sid, 'stdout')
