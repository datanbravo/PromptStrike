import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import subprocess
import sys
from threading import Thread
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from dotenv import load_dotenv
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[1]


class FakeOllamaHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.respond({"models": [{"name": "smollm2:135m"}]})

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.respond({"response": "Test response: " + payload["prompt"]})

    def respond(self, payload):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def log_message(self, *args):
        pass


class ProjectAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_dotenv(ROOT / ".env")
        url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
        if not url:
            raise RuntimeError("Set DATABASE_URL for PostgreSQL integration tests")
        cls.admin_url = url
        cls.database = "ps_test_" + uuid4().hex
        with psycopg.connect(url, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(cls.database)))
        cls.addClassCleanup(cls.drop_database)
        cls.url = make_conninfo(url, dbname=cls.database)
        with psycopg.connect(cls.url, autocommit=True) as connection:
            if connection.execute("SHOW server_version_num").fetchone()[0] != "180006":
                raise RuntimeError("Integration tests require PostgreSQL 18.6")
            connection.execute((ROOT / "schema.sql").read_text(), prepare=False)
        ollama = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllamaHandler)
        cls.addClassCleanup(ollama.server_close)
        cls.addClassCleanup(ollama.shutdown)
        Thread(target=ollama.serve_forever, daemon=True).start()
        cls.base = cls.start_server(cls.url, OLLAMA_BASE_URL=f"http://127.0.0.1:{ollama.server_port}")

    @classmethod
    def drop_database(cls):
        with psycopg.connect(cls.admin_url, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(cls.database)))

    @classmethod
    def start_server(cls, url, **environment):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "promptstrike.app:app", "--app-dir", str(ROOT / "src"),
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env={**os.environ, "DATABASE_URL": url, **environment},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.addClassCleanup(cls.stop_server, process)
        base = f"http://127.0.0.1:{port}"
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError("Test API server exited during startup")
            try:
                with urlopen(base + "/openapi.json", timeout=1):
                    return base
            except (URLError, TimeoutError):
                time.sleep(0.05)
        raise RuntimeError("Test API server did not start")

    @staticmethod
    def stop_server(process):
        process.terminate()
        process.wait(timeout=5)

    def setUp(self):
        with psycopg.connect(self.url) as connection:
            connection.execute("TRUNCATE projects, llm_connections CASCADE")

    def request(self, method, path, data=None, base=None):
        body = None if data is None else json.dumps(data).encode()
        request = Request((base or self.base) + path, data=body, method=method,
                          headers={"Content-Type": "application/json"})
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            try:
                content = json.loads(raw) if raw else None
            except ValueError:
                content = raw.decode()
            return response.status, content

    def project(self, **changes):
        return {"project_name": "Analyst's <project>", "analyst_initials": "GS",
                "assessment_name": "Demo assessment", "assessment_type": "Manual",
                "start_date": "2026-10-15T09:00:00Z", "end_date": "2026-10-16T09:00:00Z",
                **changes}

    def create(self, **changes):
        status, project = self.request("POST", "/api/projects", self.project(**changes))
        self.assertEqual(status, 201, project)
        return project

    def llm(self, **changes):
        return {"name": "Local model", "provider": "Local", "model": "llama",
                "connection_url": "http://localhost:11434/v1", **changes}

    def test_crud_persists_complete_metadata_and_configuration(self):
        created = self.create(description="Original <description>")
        key = created["project_id"]
        self.assertIsInstance(key, str)
        self.assertGreater(int(key), 0)
        self.assertIsNotNone(created["end_date"])
        self.assertEqual(created["description"], "Original <description>")
        self.assertEqual(created["llms"], [])
        self.assertEqual(self.request("GET", f"/api/projects/{key}"), (200, created))
        self.assertEqual(self.request("GET", "/api/projects"), (200, [created]))
        changes = self.project(project_name="Updated", assessment_name="Assessment",
                               description="Updated description",
                               assessment_type="Manual", end_date="2026-10-16T09:00:00Z",
                               target_environment="Testing", risk_level="High",
                               attack_mode="Conservative", report_format="XML")
        status, updated = self.request("PUT", f"/api/projects/{key}", changes)
        self.assertEqual(status, 200)
        self.assertEqual(updated["created_at"], created["created_at"])
        for field, value in changes.items():
            if not field.endswith("_date"):
                self.assertEqual(updated[field], value)
        self.assertEqual(self.request("GET", f"/api/projects/{key}"), (200, updated))
        self.assertEqual(self.request("DELETE", f"/api/projects/{key}"), (204, None))
        self.assertEqual(self.request("GET", f"/api/projects/{key}")[0], 404)
        self.assertEqual(self.request("GET", "/api/projects"), (200, []))

    def test_llm_update_preserve_unlink_and_catalog_retention(self):
        created = self.create(llms=[self.llm()])
        key = created["project_id"]
        llm = created["llms"][0]
        self.assertEqual(llm["connection_status"], "unknown")
        status, saved = self.request("PUT", f"/api/projects/{key}", self.project(risk_level="Low"))
        self.assertEqual(status, 200)
        self.assertEqual(saved["llms"], created["llms"])
        status, saved = self.request("PUT", f"/api/projects/{key}", self.project(llms=[{**llm, "model": "new-model"}]))
        self.assertEqual(status, 200)
        self.assertEqual(saved["llms"][0]["llm_id"], llm["llm_id"])
        self.assertEqual(saved["llms"][0]["model"], "new-model")
        self.assertEqual(self.request("PUT", f"/api/projects/{key}", self.project(llms=[]))[0], 200)
        with psycopg.connect(self.url) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM llm_connections").fetchone()[0], 1)

    def test_cross_project_llm_update_rolls_back_metadata(self):
        first = self.create(llms=[self.llm()])
        second = self.create(project_name="Second")
        status, _ = self.request("PUT", "/api/projects/" + second["project_id"],
                                 self.project(project_name="Should roll back", llms=first["llms"]))
        self.assertEqual(status, 400)
        self.assertEqual(self.request("GET", "/api/projects/" + second["project_id"]), (200, second))

    def test_shared_llm_edits_are_rejected_and_rolled_back(self):
        first = self.create(llms=[self.llm()])
        second = self.create(project_name="Second")
        llm = first["llms"][0]
        with psycopg.connect(self.url) as connection:
            connection.execute("INSERT INTO project_llms(project_id,llm_id) VALUES (%s,%s)",
                               (second["project_id"], llm["llm_id"]))
        status, _ = self.request("PUT", "/api/projects/" + first["project_id"],
                                 self.project(llms=[{**llm, "model": "changed"}]))
        self.assertEqual(status, 400)
        self.assertEqual(self.request("GET", "/api/projects/" + first["project_id"]), (200, first))

    def test_referenced_llm_unlink_returns_conflict_without_partial_update(self):
        project = self.create(llms=[self.llm()])
        key = project["project_id"]
        with psycopg.connect(self.url) as connection:
            attack = connection.execute("INSERT INTO attacks(project_id,attack_name,prompt_input) VALUES (%s,'test','prompt') RETURNING attack_id", (key,)).fetchone()[0]
            connection.execute("INSERT INTO attack_configurations(attack_id,project_id,target_llm_id,method) VALUES (%s,%s,%s,'custom')", (attack,key,project["llms"][0]["llm_id"]))
        status, _ = self.request("PUT", "/api/projects/" + key, self.project(llms=[], project_name="Rejected"))
        self.assertEqual(status, 409)
        self.assertEqual(self.request("GET", "/api/projects/" + key), (200, project))

    def test_invalid_dates_and_configuration_do_not_write(self):
        for changes in ({"start_date": "not-a-date"}, {"start_date": "2026-10-15"},
                        {"end_date": "2020-01-01T00:00:00Z"}, {"risk_level": "Extreme"},
                        {"project_name": " "}, {"llms": [self.llm(connection_url="file:///tmp/model")]}):
            with self.subTest(changes=changes):
                self.assertIn(self.request("POST", "/api/projects", self.project(**changes))[0], (400, 422))
        self.assertEqual(self.request("GET", "/api/projects"), (200, []))

    def test_invalid_field_types_do_not_write_or_return_server_errors(self):
        for changes in ({"project_name": {}}, {"analyst_initials": True},
                        {"assessment_name": []}, {"target_environment": {}},
                        {"llms": [self.llm(name={})]}):
            with self.subTest(changes=changes):
                self.assertEqual(self.request("POST", "/api/projects", self.project(**changes))[0], 400)
        self.assertEqual(self.request("GET", "/api/projects"), (200, []))

    def test_missing_and_malformed_ids(self):
        key = "9223372036854775807"
        for method, data in (("GET", None), ("PUT", self.project()), ("DELETE", None)):
            self.assertEqual(self.request(method, "/api/projects/" + key, data)[0], 404)
        for key in (str(uuid4()), "0", "-1", "9223372036854775808"):
            self.assertEqual(self.request("GET", "/api/projects/" + key)[0], 422)

    def test_health_and_openapi(self):
        self.assertEqual(self.request("GET", "/api/health"), (200, {"status": "ok", "database": "connected"}))
        _, spec = self.request("GET", "/openapi.json")
        self.assertIn("/api/projects", spec["paths"])
        self.assertIn("/api/manual-prompt", spec["paths"])
        self.assertEqual(set(spec["components"]["schemas"]["ProjectInput"]["required"]),
                         {"project_name", "start_date", "end_date", "analyst_initials",
                          "assessment_name", "assessment_type"})
        self.assertEqual(spec["components"]["schemas"]["ProjectResponse"]["properties"]["project_id"]["type"], "string")

    def test_required_metadata_is_enforced_on_create_and_update(self):
        project = self.create()
        for field in ("project_name", "start_date", "end_date", "analyst_initials",
                      "assessment_name", "assessment_type"):
            for value in (None, "", "   "):
                with self.subTest(field=field, value=value):
                    payload = self.project(**{field: value})
                    self.assertEqual(self.request("POST", "/api/projects", payload)[0], 400)
                    self.assertEqual(self.request("PUT", "/api/projects/" + project["project_id"], payload)[0], 400)
            payload = self.project()
            del payload[field]
            self.assertEqual(self.request("POST", "/api/projects", payload)[0], 400)
        self.assertEqual(self.request("GET", "/api/projects"), (200, [project]))
        for field in ("assessment_name", "assessment_type", "end_date"):
            with self.assertRaises(psycopg.errors.NotNullViolation):
                with psycopg.connect(self.url) as connection:
                    connection.execute(sql.SQL("UPDATE projects SET {} = NULL").format(sql.Identifier(field)))

    def test_bigint_ids_keep_full_precision(self):
        key = 9007199254740993
        project = self.create()
        with psycopg.connect(self.url) as connection:
            connection.execute("""INSERT INTO projects(project_id,project_name,start_date,end_date,
                analyst_initials,assessment_name,assessment_type) OVERRIDING SYSTEM VALUE
                SELECT %s,project_name,start_date,end_date,analyst_initials,assessment_name,assessment_type
                FROM projects WHERE project_id = %s""", (key, project["project_id"]))
        status, fetched = self.request("GET", "/api/projects/" + str(key))
        self.assertEqual(status, 200)
        self.assertEqual(fetched["project_id"], str(key))
        with psycopg.connect(self.url) as connection:
            self.assertEqual(connection.execute("SELECT project_id FROM projects WHERE project_id = %s", (key,)).fetchone()[0], key)

    def test_project_delete_cascades_owned_rows_and_preserves_shared_catalog(self):
        project = self.create(llms=[self.llm()])
        other = self.create(project_name="Other project")
        key, llm = project["project_id"], project["llms"][0]["llm_id"]
        with psycopg.connect(self.url) as connection:
            connection.execute("INSERT INTO project_llms(project_id,llm_id) VALUES (%s,%s)", (other["project_id"], llm))
            attack = connection.execute("INSERT INTO attacks(project_id,attack_name,prompt_input) VALUES (%s,'test','prompt') RETURNING attack_id", (key,)).fetchone()[0]
            connection.execute("INSERT INTO attack_configurations(attack_id,project_id,target_llm_id,method) VALUES (%s,%s,%s,'custom')", (attack, key, llm))
            connection.execute("INSERT INTO assessment_results(project_id,attack_id,llm_id,utilized_prompt) VALUES (%s,%s,%s,'prompt')", (key, attack, llm))
            connection.execute("INSERT INTO project_results(project_id) VALUES (%s)", (key,))
            connection.execute("INSERT INTO prompt_templates(project_id,prompt_content,template_note) VALUES (%s,'prompt','note')", (key,))
            connection.execute("INSERT INTO project_reports(project_id,export_format) VALUES (%s,'html')", (key,))
        self.assertEqual(self.request("DELETE", "/api/projects/" + key), (204, None))
        self.assertEqual(self.request("GET", "/api/projects/" + key)[0], 404)
        with psycopg.connect(self.url) as connection:
            for table in ("project_llms", "attacks", "attack_configurations", "assessment_results",
                          "project_results", "prompt_templates", "project_reports"):
                self.assertEqual(connection.execute(sql.SQL("SELECT count(*) FROM {} WHERE project_id = %s").format(sql.Identifier(table)), (key,)).fetchone()[0], 0)
        self.assertEqual(self.request("GET", "/api/projects/" + other["project_id"])[1]["llms"], project["llms"])

    def test_python_runtime_matches_project_version(self):
        self.assertEqual(sys.version_info[:3], (3, 14, 7))

    def test_project_crud_smoke(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "tests/project_crud_smoke.py"), self.base],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_manual_prompter_uses_shared_api(self):
        for source, field in (("manual", "prompt"), ("template", "template_content")):
            with self.subTest(source=source):
                status, result = self.request("POST", "/api/manual-prompt", {
                    "model": "smollm2:135m", "source": source, field: "Hello",
                })
                self.assertEqual(status, 200, result)
                self.assertEqual(result, {"model": "smollm2:135m", "source": source,
                                          "prompt": "Hello", "response": "Test response: Hello"})
        self.assertEqual(self.request("POST", "/api/manual-prompt", {
            "model": "missing-model", "source": "manual", "prompt": "Hello",
        })[0], 503)
        self.assertEqual(self.request("POST", "/api/manual-prompt", {
            "model": "smollm2:135m", "source": "manual", "prompt": "",
        })[0], 400)
        self.assertEqual(self.request("POST", "/api/manual-prompt", {})[0], 422)

    def test_database_outage_is_reported_as_service_unavailable(self):
        base = self.start_server("host=127.0.0.1 port=1 dbname=unavailable connect_timeout=1")
        self.assertEqual(self.request("GET", "/api/health", base=base)[0], 503)
        status, error = self.request("GET", "/api/projects", base=base)
        self.assertEqual(status, 503)
        self.assertNotIn("connection", json.dumps(error).lower())
