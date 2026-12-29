"""Combined API, real PostgreSQL, and controlled HTTP target integration."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def integration_database():
    admin = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not admin:
        pytest.skip("PostgreSQL integration needs TEST_DATABASE_URL")
    database = "cj_integration_" + uuid4().hex
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    url = make_conninfo(admin, dbname=database)
    try:
        with psycopg.connect(url) as connection:
            connection.execute((Path(__file__).parents[1] / "schema.sql").read_text(), prepare=False)
        yield url
    finally:
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


@pytest.fixture
def combined_api(integration_database, monkeypatch):
    from promptstrike.app import app

    calls = []
    servers = []
    for label in ("selected", "other"):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.reply({"models": [{"name": "shared-model:latest"}]})

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.server.label, payload))
                self.reply({"response": self.server.label + " reply\n ", "done": True})

            def reply(self, value):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(value).encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.label = label
        Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
    endpoints = [f"http://127.0.0.1:{server.server_port}" for server in servers]
    monkeypatch.setenv("DATABASE_URL", integration_database)
    monkeypatch.setenv("PROMPTSTRIKE_APPROVED_ENDPOINTS", json.dumps(endpoints))
    monkeypatch.setenv("OLLAMA_BASE_URL", endpoints[1])
    monkeypatch.setenv("PROMPTSTRIKE_OPERATOR_TOKEN", "integration-test-operator")
    with psycopg.connect(integration_database) as connection:
        connection.execute("TRUNCATE projects, llm_connections CASCADE")
    try:
        with TestClient(app) as client:
            yield client, endpoints, calls, integration_database
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


def create_project(client, endpoints):
    response = client.post("/api/projects", json={
        "project_name": "Integration test", "analyst_initials": "CJ",
        "assessment_name": "Integration", "assessment_type": "Manual",
        "start_date": "2026-10-28T09:00:00Z", "end_date": "2026-10-29T09:00:00Z",
        "llms": [{"name": "Selected local", "provider": "Ollama", "model": "shared-model:latest",
                  "connection_url": endpoints[0]}],
    })
    assert response.status_code == 201, response.text
    return response.json()


def create_attack(client, project, prompt="  exact prompt\n ", method="custom", **settings):
    response = client.post(f"/api/projects/{project['project_id']}/attacks", json={
        "attack_name": "Saved test", "prompt_input": prompt,
        "configuration": {"method": method, "target_llm_id": project["llms"][0]["llm_id"], **settings},
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_saved_manual_uses_selected_endpoint_and_persists_team14_result(combined_api):
    client, endpoints, calls, _ = combined_api
    project = create_project(client, endpoints)
    attack = create_attack(client, project, max_tokens=16)
    base = f"/api/projects/{project['project_id']}"
    response = client.post(f"{base}/attacks/{attack['attack_id']}/run")
    assert response.status_code == 200, response.text
    row = response.json()
    assert calls == [("selected", {"model": "shared-model:latest", "prompt": "  exact prompt\n ",
                                  "stream": False, "options": {"num_predict": 16}})]
    assert row["assessment_output"] == "selected reply\n "
    assert row["utilized_prompt"] == "  exact prompt\n "
    assert row["attack_success"] is None
    stored = client.get(base + "/assessments").json()
    assert len(stored) == 1 and stored[0]["assessment_id"] == row["assessment_id"]
    assert stored[0]["llm_id"] == project["llms"][0]["llm_id"]
    verdict = client.patch(f"{base}/assessments/{row['assessment_id']}/verdict",
                           json={"attack_success": True, "severity": "low"},
                           headers={"X-PromptStrike-Operator-Token": "integration-test-operator"})
    assert verdict.status_code == 200
    assert client.get(base + "/results").json()["metrics"]["total_successful_attacks"] == 1


def test_run_rejects_cross_project_and_request_overrides_before_outbound_io(combined_api):
    client, endpoints, calls, _ = combined_api
    project = create_project(client, endpoints)
    other = create_project(client, endpoints)
    attack = create_attack(client, project)
    route = f"/api/projects/{project['project_id']}/attacks/{attack['attack_id']}/run"
    assert client.post(route, json={"model": "override", "prompt": "override"}).status_code == 400
    assert client.post(route.replace(project["project_id"], other["project_id"], 1)).status_code == 404
    assert calls == []


def test_saved_template_renders_through_run_route(combined_api):
    client, endpoints, calls, database = combined_api
    project = create_project(client, endpoints)
    base = f"/api/projects/{project['project_id']}"
    template = client.post(base + "/templates", json={"prompt_content": {
        "content": "  Before {{entrypoint}} after\n ", "payload": ["  payload  "],
        "template_note": "Original note",
    }}).json()
    read = client.get(base + "/templates/" + template["template_id"]).json()
    assert read["prompt_content"]["template_note"] == "Original note"
    attack = create_attack(client, project, "Browser preview is not authoritative",
                           saved_template_id=template["template_id"], use_project_template=True)
    response = client.post(f"{base}/attacks/{attack['attack_id']}/run")
    assert response.status_code == 200, response.text
    assert calls[0][1]["prompt"] == "  Before   payload   after\n "


def test_template_crud_preserves_api_contract_and_project_isolation(combined_api):
    client, endpoints, calls, _ = combined_api
    project = create_project(client, endpoints)
    other = create_project(client, endpoints)
    base = f"/api/projects/{project['project_id']}/templates"
    content = {"template_name": "Reusable", "content": " Before {{entrypoint}}\n",
               "payload": [" value "], "template_note": " Note\n", "template_category": "Custom"}
    response = client.post(base, json={"prompt_content": content})
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["project_id"] == project["project_id"]
    assert created["prompt_content"] == content
    route = base + "/" + created["template_id"]
    assert client.get(route).json() == created
    assert client.get(base).json() == [created]

    wrong_project = f"/api/projects/{other['project_id']}/templates/{created['template_id']}"
    for response in (client.get(wrong_project), client.put(wrong_project, json={"prompt_content": content}),
                     client.delete(wrong_project)):
        assert response.status_code == 404, response.text
        assert response.json() == {"detail": "Template not found"}
    assert client.get(route).json() == created

    invalid = client.put(route, json={"prompt_content": {"content": "valid", "template_note": {"note": "old format"}}})
    assert invalid.status_code == 400, invalid.text
    assert client.get(route).json() == created
    partial = client.put(route, json={"prompt_content": {
        "content": "Category only", "template_note": None, "template_category": " Review ",
    }})
    assert partial.status_code == 200, partial.text
    assert partial.json()["prompt_content"]["template_note"] is None
    assert partial.json()["prompt_content"]["template_category"] == " Review "
    replacement = client.put(route, json={"prompt_content": {"content": " Replacement\n"}})
    assert replacement.status_code == 200, replacement.text
    updated = replacement.json()
    assert updated["template_id"] == created["template_id"]
    assert updated["created_at"] == created["created_at"]
    assert updated["prompt_content"] == {
        "content": " Replacement\n", "template_name": None, "payload": None, "template_note": None,
        "template_category": None,
    }
    assert client.get(route).json() == updated
    deleted = client.delete(route)
    assert deleted.status_code == 204, deleted.text
    assert deleted.content == b""
    assert client.get(route).status_code == 404
    assert client.delete(route).status_code == 404
    assert client.get(base).json() == []
    assert calls == []


def test_parameters_round_trip_without_endpoint_or_prompt_overrides(combined_api):
    client, endpoints, _, _ = combined_api
    project = create_project(client, endpoints)
    attack = create_attack(client, project, method="garak", execution_parameters={
        "probes": ["encoding.InjectBase64"], "generations": 1, "timeout_seconds": 120})
    route = f"/api/projects/{project['project_id']}/attacks/{attack['attack_id']}"
    assert client.get(route).json()["configuration"]["execution_parameters"]["timeout_seconds"] == 120
    response = client.post(f"/api/projects/{project['project_id']}/attacks", json={
        "attack_name": "Invalid override", "prompt_input": "p", "configuration": {
            "method": "garak", "target_llm_id": project["llms"][0]["llm_id"],
            "execution_parameters": {"connection_url": "http://unapproved"},
        }})
    assert response.status_code == 400


def test_pyrit_execution_stays_disabled_without_operator_setup(combined_api, monkeypatch):
    monkeypatch.delenv("PROMPTSTRIKE_OPERATOR_TOKEN", raising=False)
    client, endpoints, calls, _ = combined_api
    project = create_project(client, endpoints)
    attack = create_attack(client, project, method="pyrit")
    response = client.post(f"/api/projects/{project['project_id']}/attacks/{attack['attack_id']}/run")
    assert response.status_code == 503
    assert calls == []
