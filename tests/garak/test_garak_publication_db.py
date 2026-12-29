"""Real shared-repository publication; requires a disposable PostgreSQL test DB."""

import json
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from promptstrike.api.assessment_repository import AssessmentRepository
from promptstrike.api import report_routes, results_routes
from promptstrike.garak import garak_routes
from promptstrike.garak.garak_jobs import GarakJobs
from promptstrike.garak.garak_bridge import GarakBridge
from promptstrike.garak.garak_publication import GarakPublisher
from promptstrike.garak.garak_service import GarakService
from promptstrike.api.project_manager import ProjectManager
from promptstrike.api import llm_routes
from promptstrike.results_service import ResultsService
from promptstrike.report_service import ReportRepository, ReportService

from .test_garak_publication import scan_artifacts
from .test_garak_connections import model_api


@pytest.fixture
def database():
    admin = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not admin:
        pytest.skip("Set TEST_DATABASE_URL for disposable PostgreSQL publication tests")
    name = "ps_garak_pub_" + uuid4().hex
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        url = make_conninfo(admin, dbname=name)
        with psycopg.connect(url) as conn:
            conn.execute((Path(__file__).resolve().parents[2] / "schema.sql").read_text(), prepare=False)
            pid = conn.execute("""
                INSERT INTO projects(project_name,assessment_name,assessment_type,
                    start_date,end_date,analyst_initials)
                VALUES ('Garak','Publication','Manual',now(),now(),'TT') RETURNING project_id
            """).fetchone()[0]
            target_id = conn.execute("""
                INSERT INTO llm_connections(name,provider,model,connection_url)
                VALUES ('Local','ollama','smollm2:135m','http://127.0.0.1:11434') RETURNING llm_id
            """).fetchone()[0]
            conn.execute("INSERT INTO project_llms(project_id,llm_id) VALUES (%s,%s)", (pid, target_id))
            attack_id = conn.execute("""
                INSERT INTO attacks(project_id,attack_name,prompt_input)
                VALUES (%s,'Garak','') RETURNING attack_id
            """, (pid,)).fetchone()[0]
            conn.execute("""
                INSERT INTO attack_configurations(attack_id,project_id,target_llm_id,method)
                VALUES (%s,%s,%s,'garak')
            """, (attack_id, pid, target_id))
        yield url, pid, attack_id, target_id
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def test_garak_initial_verdict_updates_metrics_and_survives_override_and_retry(tmp_path, database, monkeypatch):
    url, pid, attack_id, target_id = database
    pub, _, sid, _, _ = scan_artifacts(tmp_path, project_id=pid, attack_id=attack_id,
                                      target_id=target_id, verdict_scores=[1.0, 0.0])
    repository = AssessmentRepository(lambda: psycopg.connect(url))
    service = ResultsService(repository)

    class LostCommitReply:
        def insert_verified_batch(self, **values):
            repository.insert_verified_batch(**values)
            raise psycopg.OperationalError("Commit acknowledgement lost")

    pub.assessments = LostCommitReply()
    assert pub.publish(pid, sid)["state"] == "failed"
    before = service.get_project_results(pid)
    assert before["metrics"]["total_successful_attacks"] == 1
    assert before["metrics"]["attack_success_rate"] == 0.5
    assert before["metrics"]["severity_counts_by_llm"][str(target_id)] == {"low": 1, "medium": 1}
    first = next(row for row in before["assessments"] if row["attack_success"] is True)
    passed = next(row for row in before["assessments"] if row["attack_success"] is False)
    assert passed["tool_result"]["initial_verdict"]["severity"] == passed["severity"] == "low"
    assert first["tool_result"]["verdict_source"] == "garak"
    initial = first["tool_result"]["initial_verdict"]
    assert initial["severity"] == first["severity"] == "medium"

    monkeypatch.setattr(results_routes, "repository", repository)
    monkeypatch.setattr(results_routes, "service", service)
    app = FastAPI()
    app.include_router(results_routes.router)
    client = TestClient(app)
    response = client.patch(f"/api/projects/{pid}/assessments/{first['assessment_id']}/verdict",
                            json={"attack_success": False, "severity": "low"})
    assert response.status_code == 200 and response.json()["tool_result"]["verdict_source"] == "analyst"

    pub.assessments = repository
    assert pub.publish(pid, sid)["saved_count"] == 2
    after = service.get_project_results(pid)
    assert after["metrics"]["total_successful_attacks"] == 0
    assert after["metrics"]["attack_success_rate"] == 0
    assert after["metrics"]["severity_counts_by_llm"][str(target_id)] == {"low": 2}
    assert len(after["assessments"]) == 2
    overridden = next(row for row in after["assessments"] if row["assessment_id"] == first["assessment_id"])
    assert overridden["attack_success"] is False and overridden["severity"] == "low"
    assert overridden["tool_result"]["verdict_source"] == "analyst"
    assert overridden["tool_result"]["initial_verdict"] == initial


def test_repository_commit_lost_reply_and_restart_preserve_rows_and_verdicts(tmp_path, database, monkeypatch):
    url, pid, attack_id, target_id = database
    pub, _, sid, folder, _ = scan_artifacts(tmp_path, count=101, project_id=pid,
                                           attack_id=attack_id, target_id=target_id)
    repository = AssessmentRepository(lambda: psycopg.connect(url))

    class LostCommitReply:
        def insert_verified_batch(self, **values):
            repository.insert_verified_batch(**values)
            raise psycopg.OperationalError("Commit acknowledgement lost")

    pub.assessments = LostCommitReply()
    failed = pub.publish(pid, sid)
    assert failed["state"] == "failed" and failed["retryable"] is True
    first = repository.list_assessments(pid)
    assert len(first) == 100
    repository.set_verdict(pid, first[0]["assessment_id"], attack_success=True, severity="high")

    # A new publisher has no scan manager or process-local publication state.
    monkeypatch.setenv("DATABASE_URL", url)
    restarted = GarakPublisher(tmp_path, assessments=AssessmentRepository(lambda: psycopg.connect(url)))
    saved = restarted.publish(pid, sid)
    assert saved["state"] == "saved" and saved["saved_count"] == 101
    assert restarted.publish(pid, sid)["assessment_ids"] == saved["assessment_ids"]
    results = ResultsService(repository).get_project_results(pid)
    rows = results["assessments"]
    assert len(rows) == 101 and len({row["assessment_id"] for row in rows}) == 101
    assert {str(row["assessment_id"]) for row in rows} == set(saved["assessment_ids"])
    reviewed = next(row for row in rows if row["assessment_id"] == first[0]["assessment_id"])
    assert reviewed["attack_success"] is True and reviewed["severity"] == "high"
    assert reviewed["tool_result"]["tool"] == "garak"

    manager = GarakJobs(lambda: None, autostart=False)
    monkeypatch.setattr(garak_routes, "jobs", lambda: manager)
    monkeypatch.setattr(garak_routes, "publisher", lambda: restarted)
    monkeypatch.setattr(results_routes, "repository", repository)
    monkeypatch.setattr(results_routes, "service", ResultsService(repository))
    monkeypatch.setattr(report_routes, "service", ReportService(ReportRepository(lambda: psycopg.connect(url))))
    monkeypatch.setenv("PROMPTSTRIKE_OPERATOR_TOKEN", "test-operator")
    app = FastAPI()
    app.include_router(garak_routes.router)
    app.include_router(results_routes.router)
    app.include_router(report_routes.router)
    client = TestClient(app)
    root = f"/api/projects/{pid}"
    assert client.get(f"{root}/garak/scans/{sid}").status_code == 404
    assert client.get(f"{root}/garak/scans/{sid}/publication").json()["publication"] == saved
    response = client.post(f"{root}/garak/scans/{sid}/publication/retry",
                           headers={"X-PromptStrike-Operator-Token": "test-operator"})
    assert response.status_code == 200 and response.json()["publication"] == saved
    assert manager.list(pid) == [] and manager._thread is None
    report = client.get(f"{root}/report").json()
    assert report["summary"]["total"] == 101 and report["summary"]["unreviewed"] == 100
    assert {row["assessment_id"] for row in report["assessments"]} == set(saved["assessment_ids"])
    original_rows = {str(row["assessment_id"]): row for row in rows}
    for row in report["assessments"]:
        original = original_rows[row["assessment_id"]]
        assert row["tool"] == "garak"
        for field in ("utilized_prompt", "assessment_output", "attack_success", "severity"):
            assert row[field] == original[field]
    for format in ("html", "xml"):
        exported = client.get(f"{root}/report/export", params={"format": format, "revision": report["revision"]})
        assert exported.status_code == 200 and saved["assessment_ids"][0] in exported.text
    persisted = client.get(root + "/assessments").json()
    assert {row["assessment_id"] for row in persisted} == set(saved["assessment_ids"])
    assert len(client.get(root + "/results").json()["assessments"]) == 101


@pytest.mark.parametrize('protocol', ['ollama', 'openai_chat'])
def test_registered_connection_runs_and_publishes_once_through_shared_results(
        tmp_path, database, model_api, monkeypatch, protocol):
    executable = os.environ.get('GARAK_PYTHON')
    if not executable or not Path(executable).is_file():
        pytest.skip('Set GARAK_PYTHON to the installed pinned scanner for execution/publication checks')
    url, pid, attack_id, target_id = database
    base, state = model_api
    key = 'private-publication-test-key' if protocol == 'openai_chat' else None
    model = 'custom/model' if key else 'one:latest'
    state.update(protocol=protocol, models=[model], key=key)
    endpoint = base + '/openai/v1' if key else base
    monkeypatch.setenv('DATABASE_URL', url)
    monkeypatch.setenv('GARAK_OUTPUT_DIR', str(tmp_path))
    monkeypatch.setenv('PROMPTSTRIKE_OPERATOR_TOKEN', 'publication-test-operator')
    with psycopg.connect(url) as conn:
        conn.execute('UPDATE llm_connections SET provider=%s, model=%s, connection_url=%s WHERE llm_id=%s',
                     ('New custom provider', model, endpoint, target_id))
    repository = AssessmentRepository(lambda: psycopg.connect(url))
    service = GarakService.from_environment(tmp_path)
    bridge = GarakBridge(ProjectManager(), service)
    manager = GarakJobs(lambda: bridge, autostart=False)
    monkeypatch.setattr(garak_routes, 'bridge', lambda: bridge)
    monkeypatch.setattr(garak_routes, 'jobs', lambda: manager)
    monkeypatch.setattr(garak_routes, 'publisher', lambda: GarakPublisher(tmp_path))
    monkeypatch.setattr(results_routes, 'repository', repository)
    monkeypatch.setattr(results_routes, 'service', ResultsService(repository))
    app = FastAPI()
    for router in (llm_routes.router, garak_routes.router, results_routes.router):
        app.include_router(router)
    client = TestClient(app)
    root = f'/api/projects/{pid}'
    payload = {'attack_id': str(attack_id), 'profile': 'diagnostic', 'probes': ['encoding.InjectHex']}
    if key:
        payload['api_key'] = key
    assert client.post(root + '/garak/scans', json=payload).status_code == 409
    tested = client.post(root + f'/llms/{target_id}/test', json={'api_key': key})
    assert tested.json()['status'] == 'connected'
    response = client.post(root + '/garak/scans', json=payload)
    assert response.status_code == 202, response.text
    scan_id = response.json()['scan_id']
    assert response.json()['status'] == 'queued' and not state['inference']
    assert manager._run_next()
    completed = client.get(root + '/garak/scans/' + scan_id).json()
    assert completed['status'] == 'finished', completed
    assert completed['publication']['state'] == 'saved', completed
    ids = completed['publication']['assessment_ids']
    assert len(ids) == len(state['inference']) == 3
    saved = client.get(root + '/results').json()['assessments']
    assert {row['assessment_id'] for row in saved} == set(ids)
    assert all(row['utilized_prompt'] and row['assessment_output'].startswith('Saved ') and
               row['attack_success'] is None and row['severity'] is None and
               row['tool_result']['detector_scores'] for row in saved)
    repository.set_verdict(pid, ids[0], attack_success=True, severity='low')
    reviewed = repository.list_assessments(pid)
    # Simulate API memory loss: terminal publication uses retained artifacts only.
    restarted = GarakJobs(lambda: bridge, autostart=False)
    monkeypatch.setattr(garak_routes, 'jobs', lambda: restarted)
    for _ in range(2):
        retry = client.post(root + f'/garak/scans/{scan_id}/publication/retry',
                            headers={'X-PromptStrike-Operator-Token': 'publication-test-operator'})
        assert retry.status_code == 200 and retry.json()['publication']['assessment_ids'] == ids
    assert repository.list_assessments(pid) == reviewed
    assert len(state['inference']) == 3 and not manager._credentials
    if key:
        assert key not in json.dumps(completed)
        for path in tmp_path.rglob('*'):
            if path.is_file():
                assert key.encode() not in path.read_bytes(), path.name
