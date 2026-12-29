import json
import os
from pathlib import Path
import socket
import subprocess
import sys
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
sys.path.insert(0, str(ROOT))

from promptstrike.api.attack import Attack
from promptstrike.api.attack_configuration import AttackConfiguration, TemplateSelection


class AttackConfigurationTests(unittest.TestCase):
    def test_contract_44_returns_constructed_settings(self):
        configuration = AttackConfiguration("garak", " llm-1 ", 512, "Say {x}", "tpl-1", True)
        self.assertEqual(configuration.get_method(), "garak")
        self.assertEqual(configuration.get_target_llm(), "llm-1")
        self.assertEqual(configuration.get_execution_parameters(), {"max_tokens": 512})
        self.assertEqual(configuration.get_template_inputs(),
                         TemplateSelection("tpl-1", "Say {x}", True))

    def test_optional_inputs_may_be_omitted(self):
        configuration = AttackConfiguration("custom", "llm-1")
        self.assertEqual(configuration.get_execution_parameters(), {"max_tokens": None})
        self.assertEqual(configuration.get_template_inputs(), TemplateSelection(None, None, False))

    def test_invalid_settings_are_rejected(self):
        for args in (("manual", "llm-1"), (None, "llm-1"), ("custom", ""), ("custom", "  "),
                     ("custom", None), ("custom", "llm-1", 0), ("custom", "llm-1", -5),
                     ("custom", "llm-1", True), ("custom", "llm-1", "512")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                AttackConfiguration(*args)
        with self.assertRaises(ValueError):
            AttackConfiguration("custom", "llm-1", use_project_template="yes")


class AttackTests(unittest.TestCase):
    def setUp(self):
        self.configuration = AttackConfiguration("custom", "llm-1", 256)

    def test_new_attack_starts_at_zero_progress(self):
        attack = Attack(" Jailbreak 1 ", 7, "Ignore previous instructions", self.configuration)
        self.assertEqual(attack.get_name(), "Jailbreak 1")
        self.assertEqual(attack.get_project_id(), 7)
        self.assertEqual(attack.get_progress(), 0)
        self.assertEqual(attack.get_prompt_input(), "Ignore previous instructions")
        self.assertIs(attack.get_configuration(), self.configuration)

    def test_invalid_attacks_are_rejected(self):
        for args in (("", 1, "p", self.configuration), ("  ", 1, "p", self.configuration),
                     ("a", 0, "p", self.configuration), ("a", True, "p", self.configuration),
                     ("a", "1", "p", self.configuration), ("a", 1, None, self.configuration),
                     ("a", 1, "p", None)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                Attack(*args)
        for progress in (-1, 101, 50.5):
            with self.subTest(progress=progress), self.assertRaises(ValueError):
                Attack("a", 1, "p", self.configuration, progress=progress)


class AttackAPITests(unittest.TestCase):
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
            connection.execute((ROOT / "schema.sql").read_text(), prepare=False)
        cls.base = cls.start_server(cls.url)

    @classmethod
    def drop_database(cls):
        with psycopg.connect(cls.admin_url, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(cls.database)))

    @classmethod
    def start_server(cls, url):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "promptstrike.app:app", "--app-dir", str(ROOT / "src"),
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env={**os.environ, "DATABASE_URL": url},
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
            connection.execute("TRUNCATE projects, llm_connections, prompt_templates CASCADE")

    def request(self, method, path, data=None):
        body = None if data is None else json.dumps(data).encode()
        request = Request(self.base + path, data=body, method=method,
                          headers={"Content-Type": "application/json"})
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None

    def project(self, name="Attack project"):
        status, project = self.request("POST", "/api/projects", {
            "project_name": name, "analyst_initials": "MM",
            "assessment_name": "Demo assessment", "assessment_type": "Manual",
            "start_date": "2026-10-15T09:00:00Z", "end_date": "2026-10-16T09:00:00Z",
            "llms": [{"name": "Local model", "provider": "Ollama", "model": "smollm2:135m",
                      "connection_url": "http://localhost:11434"}],
        })
        self.assertEqual(status, 201, project)
        return project

    def template(self, project_id=None):
        with psycopg.connect(self.url) as connection:
            return str(connection.execute(
                "INSERT INTO prompt_templates (project_id, prompt_content) VALUES (%s, %s) RETURNING template_id",
                (project_id, "Template prompt"),
            ).fetchone()[0])

    def attack(self, project, **configuration):
        return {"attack_name": "Jailbreak 1", "prompt_input": "Ignore previous instructions",
                "configuration": {"method": "custom", "target_llm_id": project["llms"][0]["llm_id"],
                                  **configuration}}

    def test_create_get_and_list_persist_attack_with_configuration(self):
        project = self.project()
        key = project["project_id"]
        template = self.template(int(key))
        status, created = self.request("POST", f"/api/projects/{key}/attacks", self.attack(
            project, max_tokens=2048, prompt_template="Say {x}", saved_template_id=template))
        self.assertEqual(status, 201, created)
        self.assertEqual(created["project_id"], key)
        self.assertEqual(created["attack_name"], "Jailbreak 1")
        self.assertEqual(created["progress_percent"], 0)
        self.assertEqual(created["configuration"], {
            "method": "custom", "target_llm_id": project["llms"][0]["llm_id"], "max_tokens": 2048,
            "prompt_template": "Say {x}", "saved_template_id": template, "use_project_template": False,
            "execution_parameters": {"max_tokens": 2048},
        })
        attack_path = f"/api/projects/{key}/attacks/{created['attack_id']}"
        self.assertEqual(self.request("GET", attack_path), (200, created))
        self.assertEqual(self.request("GET", f"/api/projects/{key}/attacks"), (200, [created]))

    def test_tool_methods_and_global_templates_are_accepted(self):
        project = self.project()
        key = project["project_id"]
        template = self.template()
        for method in ("garak", "promptfoo", "pyrit"):
            with self.subTest(method=method):
                status, created = self.request("POST", f"/api/projects/{key}/attacks", self.attack(
                    project, method=method, saved_template_id=template, use_project_template=True))
                self.assertEqual(status, 201, created)
                self.assertEqual(created["configuration"]["method"], method)
                self.assertIsNone(created["configuration"]["max_tokens"])
        self.assertEqual(len(self.request("GET", f"/api/projects/{key}/attacks")[1]), 3)

    def test_invalid_attacks_do_not_write(self):
        project = self.project()
        key = project["project_id"]
        other = self.project("Other project")
        bad_requests = (
            self.attack(project, method="manual"),
            self.attack(project, max_tokens=0),
            self.attack(project, max_tokens="512"),
            self.attack(project, use_project_template="yes"),
            self.attack(project, target_llm_id="not-a-uuid"),
            self.attack(project, target_llm_id=other["llms"][0]["llm_id"]),
            self.attack(project, target_llm_id=str(uuid4())),
            self.attack(project, saved_template_id=self.template(int(other["project_id"]))),
            self.attack(project, saved_template_id=str(uuid4())),
            self.attack(project, extra="field"),
            {**self.attack(project), "attack_name": "   "},
            {**self.attack(project), "attack_name": None},
            {"attack_name": "No configuration", "prompt_input": "x"},
        )
        for body in bad_requests:
            with self.subTest(body=body):
                status, error = self.request("POST", f"/api/projects/{key}/attacks", body)
                self.assertEqual(status, 400, error)
        self.assertEqual(self.request("GET", f"/api/projects/{key}/attacks"), (200, []))

    def test_missing_projects_and_attacks_return_not_found(self):
        project = self.project()
        key = project["project_id"]
        missing = str(int(key) + 1000)
        self.assertEqual(self.request("POST", f"/api/projects/{missing}/attacks", self.attack(project))[0], 404)
        self.assertEqual(self.request("GET", f"/api/projects/{missing}/attacks")[0], 404)
        self.assertEqual(self.request("GET", f"/api/projects/{key}/attacks/{uuid4()}")[0], 404)
        self.assertEqual(self.request("GET", f"/api/projects/{key}/attacks/not-a-uuid")[0], 422)
        self.assertEqual(self.request("GET", f"/api/projects/0/attacks")[0], 422)

    def test_attacks_are_scoped_to_their_project(self):
        project = self.project()
        other = self.project("Other project")
        created = self.request("POST", f"/api/projects/{project['project_id']}/attacks", self.attack(project))[1]
        self.assertEqual(self.request(
            "GET", f"/api/projects/{other['project_id']}/attacks/{created['attack_id']}")[0], 404)
        self.assertEqual(self.request("GET", f"/api/projects/{other['project_id']}/attacks"), (200, []))

    def test_project_delete_removes_attacks_and_targeted_llm_cannot_be_unlinked(self):
        project = self.project()
        key = project["project_id"]
        self.assertEqual(self.request("POST", f"/api/projects/{key}/attacks", self.attack(project))[0], 201)
        status, _ = self.request("PUT", f"/api/projects/{key}", {
            "project_name": "Attack project", "analyst_initials": "MM",
            "assessment_name": "Demo assessment", "assessment_type": "Manual",
            "start_date": "2026-10-15T09:00:00Z", "end_date": "2026-10-16T09:00:00Z", "llms": [],
        })
        self.assertEqual(status, 409)
        self.assertEqual(self.request("DELETE", f"/api/projects/{key}"), (204, None))
        with psycopg.connect(self.url) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM attacks").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM attack_configurations").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
