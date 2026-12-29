"""Persistence integration tests for PyRIT assessments and project results."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from fastapi import FastAPI
from fastapi.testclient import TestClient

from promptstrike.api import pyrit_routes, pyrit_web_routes, results_routes
from promptstrike.api.assessment_repository import AssessmentRepository, AssessmentBatchConflict
from promptstrike.pyrit_normalizer import normalize_pyrit_attack
from promptstrike.results_service import ResultsService

ROOT = Path(__file__).resolve().parents[1]


class AssessmentPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.admin_url = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
        if not cls.admin_url:
            raise unittest.SkipTest("Set TEST_DATABASE_URL for disposable PostgreSQL integration tests")
        cls.database = "ps_team14_" + uuid4().hex
        with psycopg.connect(cls.admin_url, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(cls.database)))
        cls.addClassCleanup(cls.drop_database)
        cls.url = make_conninfo(cls.admin_url, dbname=cls.database)
        with psycopg.connect(cls.url, autocommit=True) as conn:
            if conn.execute("SHOW server_version_num").fetchone()[0] != "180006":
                raise RuntimeError("Integration tests require PostgreSQL 18.6")
            conn.execute((ROOT / "schema.sql").read_text(), prepare=False)

    @classmethod
    def drop_database(cls):
        with psycopg.connect(cls.admin_url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(cls.database)))

    def setUp(self):
        with psycopg.connect(self.url) as conn:
            conn.execute("TRUNCATE projects, llm_connections CASCADE")
            self.project_id = conn.execute("""
                INSERT INTO projects(project_name,assessment_name,assessment_type,
                    start_date,end_date,analyst_initials)
                VALUES ('Results test','Assessment','Manual',now(),now(),'TT')
                RETURNING project_id
            """).fetchone()[0]
            self.llm_id = conn.execute("""
                INSERT INTO llm_connections(name,provider,model,connection_url)
                VALUES ('Local model','ollama','smollm2:135m','http://127.0.0.1:11434/v1')
                RETURNING llm_id
            """).fetchone()[0]
            conn.execute("INSERT INTO project_llms(project_id,llm_id) VALUES (%s,%s)",
                         (self.project_id, self.llm_id))
            self.attack_id = conn.execute("""
                INSERT INTO attacks(project_id,attack_name,prompt_input)
                VALUES (%s,'PyRIT test','Stored objective') RETURNING attack_id
            """, (self.project_id,)).fetchone()[0]
            conn.execute("""
                INSERT INTO attack_configurations(attack_id,project_id,target_llm_id,method)
                VALUES (%s,%s,%s,'pyrit')
            """, (self.attack_id, self.project_id, self.llm_id))
        self.repository = AssessmentRepository(lambda: psycopg.connect(self.url))
        self.batch_id = uuid4()

    def row(self, **changes):
        return normalize_pyrit_attack({
            "outcome": "undetermined", "utilized_prompt": "  actual\n prompt  ",
            "assessment_output": " exact reply\n", **changes,
        }, project_id=self.project_id, attack_id=self.attack_id, llm_id=self.llm_id)

    def import_rows(self, rows, **changes):
        return self.repository.insert_verified_batch(**({
            "project_id": self.project_id, "attack_id": self.attack_id,
            "llm_id": self.llm_id, "batch_id": self.batch_id, "assessments": rows,
        } | changes))

    def test_http_import_read_and_verdict_use_real_records_and_refresh_metrics(self):
        app = FastAPI()
        app.include_router(pyrit_routes.router)
        app.include_router(results_routes.router)
        path = f"/api/projects/{self.project_id}"
        body = {"batch_id": str(self.batch_id), "attacks": [self.row()["tool_result"]]}
        with patch.dict(os.environ, {"DATABASE_URL": self.url,
                                    "PROMPTSTRIKE_OPERATOR_TOKEN": "local-test-token"}), TestClient(app) as client:
            imported = client.post(f"{path}/attacks/{self.attack_id}/pyrit/import", json=body,
                                   headers={"X-PromptStrike-Operator-Token": "local-test-token"})
            self.assertEqual(imported.status_code, 201, imported.text)
            first = client.get(path + "/results")
            self.assertEqual(first.status_code, 200, first.text)
            record = first.json()["assessments"][0]
            self.assertEqual(record["utilized_prompt"], "  actual\n prompt  ")
            self.assertEqual(record["assessment_output"], " exact reply\n")
            self.assertIsNone(record["attack_success"])
            self.assertEqual(first.json()["metrics"]["total_successful_attacks"], 0)
            changed = client.patch(f"{path}/assessments/{record['assessment_id']}/verdict",
                                   json={"attack_success": True, "severity": "high"},
                                   headers={"X-PromptStrike-Operator-Token": "local-test-token"})
            self.assertEqual(changed.status_code, 200, changed.text)
            self.assertIs(changed.json()["attack_success"], True)
            retry = client.post(f"{path}/attacks/{self.attack_id}/pyrit/import", json=body,
                                headers={"X-PromptStrike-Operator-Token": "local-test-token"})
            self.assertEqual(retry.status_code, 201, retry.text)
            self.assertEqual(retry.json()["assessment_ids"], imported.json()["assessment_ids"])
            untouched = client.patch(f"{path}/assessments/{record['assessment_id']}/verdict",
                                     json={"attack_success": True},
                                     headers={"X-PromptStrike-Operator-Token": "local-test-token"})
            self.assertEqual(untouched.status_code, 200, untouched.text)
            self.assertEqual(untouched.json()["severity"], "high")
            current = client.get(path + "/results").json()
            self.assertEqual(current["metrics"]["total_successful_attacks"], 1)
            self.assertEqual(current["metrics"]["severity_counts_by_llm"], {str(self.llm_id): {"high": 1}})
            self.assertEqual(current["project_id"], str(self.project_id))
            self.assertEqual(current["assessments"][0]["project_id"], str(self.project_id))
        with psycopg.connect(self.url) as conn:
            self.assertEqual(conn.execute("SELECT total_successful_attacks FROM project_results WHERE project_id=%s",
                                          (self.project_id,)).fetchone()[0], 1)

    def test_sdk_template_response_is_saved_and_reviewable_without_cli_backend(self):
        with psycopg.connect(self.url) as conn:
            template_id = conn.execute("""
                INSERT INTO prompt_templates(project_id,prompt_content,payload)
                VALUES (%s,'  Before {{entrypoint}} after  ','["payload"]') RETURNING template_id
            """, (self.project_id,)).fetchone()[0]
            conn.execute("UPDATE llm_connections SET connection_status='connected' WHERE llm_id=%s",
                         (self.llm_id,))
            conn.execute("""UPDATE attack_configurations
                SET saved_template_id=%s,use_project_template=true WHERE attack_id=%s
            """, (template_id, self.attack_id))
        app = FastAPI()
        app.include_router(pyrit_web_routes.router)
        app.include_router(results_routes.router)
        base = f"/api/projects/{self.project_id}"
        env = {"DATABASE_URL": self.url, "PROMPTSTRIKE_OPERATOR_TOKEN": "test-operator",
               "PROMPTSTRIKE_PYRIT_SDK_ENABLED": "1",
               "PROMPTSTRIKE_APPROVED_ENDPOINTS": '["http://127.0.0.1:11434/v1"]',
               "PYRIT_ACTIVE_LLM_ID": str(self.llm_id), "PYRIT_ACTIVE_MODEL": "smollm2:135m",
               "PYRIT_ACTIVE_ENDPOINT": "http://127.0.0.1:11434/v1"}
        auth = {"X-PromptStrike-Operator-Token": "test-operator"}
        with patch.dict(os.environ, env), patch.object(pyrit_web_routes, "PyritWebRunner") as runner, \
             patch.object(pyrit_web_routes, "executor") as executor, TestClient(app) as client:
            runner.return_value.run.return_value = {"response": "  actual reply  "}
            executor.submit.side_effect = lambda func, *args: func(*args)
            launched = client.post(f"{base}/attacks/{self.attack_id}/pyrit-web/run", headers=auth)
            self.assertEqual(launched.status_code, 202, launched.text)
            assessment_id = launched.json()['assessment_id']
            polled = client.get(f"{base}/attacks/{self.attack_id}/pyrit-web/assessments/{assessment_id}", headers=auth)
            self.assertEqual(polled.status_code, 200, polled.text)
            self.assertEqual(polled.json()['execution_status'], 'completed')
            self.assertEqual(polled.json()['utilized_prompt'], '  Before payload after  ')
            self.assertEqual(polled.json()['assessment_output'], '  actual reply  ')
            self.assertIsNone(polled.json()['attack_success'])
            runner.return_value.run.assert_called_once()
            self.assertEqual(runner.return_value.run.call_args.kwargs['prompt'], '  Before payload after  ')
            verdict_url = f"{base}/assessments/{assessment_id}/verdict"
            self.assertEqual(client.patch(verdict_url, json={"attack_success": True}).status_code, 403)
            reviewed = client.patch(verdict_url, json={"attack_success": True, "severity": "high"}, headers=auth)
            self.assertEqual(reviewed.status_code, 200, reviewed.text)
            results = client.get(base + '/results').json()
            self.assertEqual(results['metrics']['total_successful_attacks'], 1)

    def test_identical_batch_retry_and_size_changes_preserve_existing_ids(self):
        rows = [self.row(), self.row(utilized_prompt="second")]
        saved = self.import_rows(rows)
        self.assertEqual([r["assessment_id"] for r in saved],
                         [r["assessment_id"] for r in self.import_rows(rows)])
        for changed in (rows[:1], rows + [self.row(utilized_prompt="third")],
                        [self.row(utilized_prompt="changed"), rows[1]]):
            with self.subTest(size=len(changed)), self.assertRaises(AssessmentBatchConflict):
                self.import_rows(changed)
        self.assertEqual(len(self.repository.list_assessments(self.project_id)), 2)

    def test_concurrent_identical_imports_insert_one_batch(self):
        barrier = Barrier(4)
        rows = [self.row(), self.row(utilized_prompt="second")]

        def upload(_):
            barrier.wait(timeout=5)
            return [row["assessment_id"] for row in self.import_rows(rows)]

        with ThreadPoolExecutor(max_workers=4) as pool:
            identities = list(pool.map(upload, range(4)))
        self.assertTrue(all(identity == identities[0] for identity in identities))
        self.assertEqual(len(self.repository.list_assessments(self.project_id)), 2)

    def test_reusing_a_batch_for_another_registered_llm_is_rejected(self):
        row = self.row()
        saved = self.import_rows([row])
        with psycopg.connect(self.url) as conn:
            other_llm = conn.execute("""
                INSERT INTO llm_connections(name,provider,model,connection_url)
                VALUES ('Other model','ollama','other-model','http://127.0.0.1:11434/v1')
                RETURNING llm_id
            """).fetchone()[0]
            conn.execute("INSERT INTO project_llms(project_id,llm_id) VALUES (%s,%s)",
                         (self.project_id, other_llm))
        with self.assertRaises(AssessmentBatchConflict):
            self.import_rows([{**row, 'llm_id': other_llm}], llm_id=other_llm)
        stored = self.repository.list_assessments(self.project_id)
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]['assessment_id'], saved[0]['assessment_id'])
        self.assertEqual(stored[0]['llm_id'], self.llm_id)

    def test_database_failure_rolls_back_every_imported_row_and_allows_retry(self):
        with psycopg.connect(self.url) as conn:
            conn.execute("""
                CREATE FUNCTION reject_test_prompt() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    IF NEW.utilized_prompt = 'reject-this-row' THEN
                        RAISE EXCEPTION 'forced test failure';
                    END IF;
                    RETURN NEW;
                END;
                $$;
                CREATE TRIGGER reject_test_prompt BEFORE INSERT ON assessment_results
                    FOR EACH ROW EXECUTE FUNCTION reject_test_prompt();
            """, prepare=False)
        try:
            with self.assertRaises(psycopg.Error):
                self.import_rows([self.row(), self.row(utilized_prompt="reject-this-row")])
            self.assertEqual(self.repository.list_assessments(self.project_id), [])
            saved = self.import_rows([self.row()])
            self.assertEqual(len(saved), 1)
        finally:
            with psycopg.connect(self.url) as conn:
                conn.execute("DROP TRIGGER reject_test_prompt ON assessment_results")
                conn.execute("DROP FUNCTION reject_test_prompt()")

    def test_foreign_key_failures_and_unfinished_verdicts_do_not_record_success(self):
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            row = self.row()
            wrong_llm = uuid4()
            self.import_rows([{**row, "llm_id": wrong_llm}], llm_id=wrong_llm)
        self.assertEqual(self.repository.list_assessments(self.project_id), [])
        no_reply = self.repository.insert_assessment(
            project_id=self.project_id, attack_id=self.attack_id, llm_id=self.llm_id,
            utilized_prompt="actual prompt", execution_status="completed",
        )
        with self.assertRaises(ValueError):
            self.repository.set_verdict(self.project_id, no_reply["assessment_id"],
                                        attack_success=True, severity="high")
        failed = self.repository.insert_assessment(
            project_id=self.project_id, attack_id=self.attack_id, llm_id=self.llm_id,
            utilized_prompt="actual prompt", execution_status="failed",
        )
        self.assertIsNone(self.repository.set_verdict(self.project_id, failed["assessment_id"],
                                                     attack_success=True, severity="high"))
        result = ResultsService(self.repository).get_project_results(self.project_id)
        self.assertEqual(result["metrics"]["total_successful_attacks"], 0)
        self.assertEqual(result["metrics"]["total_attacks_launched"], 2)

    def test_failed_assessment_delete_removes_only_failed_or_errored_runs(self):
        failed = self.repository.insert_assessment(
            project_id=self.project_id, attack_id=self.attack_id, llm_id=self.llm_id,
            utilized_prompt="failed prompt", execution_status="failed",
        )
        errored = self.repository.insert_assessment(
            project_id=self.project_id, attack_id=self.attack_id, llm_id=self.llm_id,
            utilized_prompt="errored prompt", execution_status="completed",
            tool_result={"error": "worker failed"},
        )
        completed = self.repository.insert_assessment(
            project_id=self.project_id, attack_id=self.attack_id, llm_id=self.llm_id,
            utilized_prompt="successful prompt", assessment_output="response",
            execution_status="completed",
        )
        app = FastAPI()
        app.include_router(results_routes.router)
        base = f"/api/projects/{self.project_id}"
        with patch.dict(os.environ, {"DATABASE_URL": self.url}), TestClient(app) as client:
            self.assertEqual(client.delete(f"{base}/assessments/{completed['assessment_id']}").status_code, 409)
            self.assertEqual(client.delete(f"{base}/assessments/{failed['assessment_id']}").status_code, 204)
            self.assertEqual(client.delete(f"{base}/assessments/{errored['assessment_id']}").status_code, 204)
            remaining = client.get(f"{base}/assessments")
            self.assertEqual(remaining.status_code, 200)
            self.assertEqual([row["assessment_id"] for row in remaining.json()], [str(completed["assessment_id"])])


