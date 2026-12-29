import os
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from promptstrike.api import pyrit_routes, results_routes
from promptstrike.api.assessment_repository import AssessmentBatchConflict
from promptstrike.exploitation_tools_prompter import AuthorizedTarget, ExploitationToolsPrompter, ToolExecutionError
from promptstrike.pyrit_config import PyritScanConfig
from promptstrike.pyrit_normalizer import normalize_pyrit_attack
from promptstrike.pyrit_prompter import PyritPrompter
from promptstrike.pyrit_runner import PyritRunner, PyritRunResult, PyritBusyError
from promptstrike.target_resolver import TargetResolver


class PyritAdapterTests(unittest.TestCase):
    def setUp(self):
        self.target = AuthorizedTarget(1, uuid4(), "ollama", "smollm2:135m",
                                       "http://127.0.0.1:11434/v1", uuid4(),
                                       connection_status="connected")

    def test_c4_subclass_preserves_real_scan_identity_without_fabricating_transcripts(self):
        self.assertIsInstance(PyritPrompter(), ExploitationToolsPrompter)
        result_id = uuid4()
        scan = PyritRunResult(("pyrit_scan",), 0, "private scanner output", result_id)
        with patch("promptstrike.pyrit_prompter.select_pyrit_model_profile"), \
             patch("promptstrike.pyrit_prompter.shutil.which", return_value="/bin/pyrit_scan"), \
             patch("promptstrike.pyrit_prompter.PyritRunner") as runner:
            runner.return_value.run.return_value = scan
            adapter = PyritPrompter()
            result = adapter.execute(self.target, "stored attack objective", {"max_concurrency": 2})
            config = runner.return_value.run.call_args.args[0]
        self.assertEqual((config.project_id, config.attack_id, config.llm_id),
                         (self.target.project_id, self.target.attack_id, self.target.llm_id))
        self.assertEqual(result.execution_status, "completed")
        self.assertTrue(result.requires_verified_import)
        self.assertIsNone(result.utilized_prompt)
        self.assertIsNone(result.assessment_output)
        self.assertEqual(result.tool_result["scenario_result_id"], str(result_id))
        self.assertEqual(result.tool_result["input_mode"], "scenario_dataset")
        self.assertNotIn("private", str(result.tool_result))

    def test_verified_connection_state_is_forwarded_to_benjamin_profile(self):
        with patch("promptstrike.pyrit_prompter.select_pyrit_model_profile") as profile, \
             patch("promptstrike.pyrit_prompter.shutil.which", return_value="/bin/pyrit_scan"):
            PyritPrompter()._connect(self.target, {})
        registered = profile.call_args.args[0]
        self.assertEqual(registered["llm_id"], self.target.llm_id)
        self.assertEqual(registered["model"], self.target.model)
        self.assertEqual(registered["provider"], "ollama")
        self.assertEqual(registered["connection_url"], self.target.connection_url)
        self.assertEqual(registered["connection_status"], "connected")

    def test_pyrit_rejects_unverified_llm_before_backend_or_scanner_access(self):
        from dataclasses import replace
        for status in (None, "unknown", "disconnected", "failed"):
            with self.subTest(status=status), \
                 patch("promptstrike.pyrit_prompter.select_pyrit_model_profile") as profile, \
                 patch("promptstrike.pyrit_prompter.shutil.which") as executable:
                target = replace(self.target, connection_status=status)
                result = PyritPrompter().execute(target)
                self.assertEqual(result.execution_status, "failed")
                self.assertEqual(result.error["code"], "target_not_verified")
                self.assertEqual(result.error["status_code"], 409)
                profile.assert_not_called()
                executable.assert_not_called()

    def test_bad_flags_are_rejected_before_any_profile_or_scanner_access(self):
        with patch("promptstrike.pyrit_prompter.select_pyrit_model_profile") as profile:
            for flags in ({"target": "other"}, {"techniques": ["--help"]},
                          {"techniques": []}, {"max_concurrency": True},
                          {"timeout_seconds": 0}, {"scenario": []},
                          {"arbitrary_option": "value"}):
                with self.subTest(flags=flags), self.assertRaises(ToolExecutionError):
                    PyritPrompter().execute(self.target, parameters=flags)
            profile.assert_not_called()

    def test_unconfigured_profile_and_missing_runtime_fail_without_a_scan(self):
        with patch("promptstrike.pyrit_prompter.PyritRunner") as runner:
            with patch.dict(os.environ, {}, clear=True):
                result = PyritPrompter().execute(self.target)
            self.assertEqual(result.error["code"], "pyrit_unavailable")
            self.assertEqual(result.execution_status, "failed")
            with patch("promptstrike.pyrit_prompter.select_pyrit_model_profile"), \
                 patch("promptstrike.pyrit_prompter.shutil.which", return_value=None):
                result = PyritPrompter().execute(self.target)
            self.assertEqual(result.error["code"], "pyrit_unavailable")
            runner.assert_not_called()

    def test_pyrit_rejects_a_stored_token_bound_it_cannot_apply(self):
        with patch("promptstrike.pyrit_prompter.select_pyrit_model_profile") as profile:
            with self.assertRaisesRegex(ToolExecutionError, "Max Tokens"):
                PyritPrompter().execute(self.target, parameters={"max_tokens": 64})
            profile.assert_not_called()

    def test_timeout_is_distinguished_and_private_failure_text_is_not_exposed(self):
        timeout = RuntimeError("private timeout transcript")
        timeout.__cause__ = subprocess.TimeoutExpired("pyrit_scan", 1)
        with patch("promptstrike.pyrit_prompter.select_pyrit_model_profile"), \
             patch("promptstrike.pyrit_prompter.shutil.which", return_value="/bin/pyrit_scan"), \
             patch("promptstrike.pyrit_prompter.PyritRunner") as runner:
            for failure, status in ((timeout, "timed_out"), (RuntimeError("private API key"), "failed")):
                with self.subTest(status=status):
                    runner.return_value.run.side_effect = failure
                    result = PyritPrompter().execute(self.target)
                    self.assertEqual(result.execution_status, status)
                    self.assertNotIn("private", str(result.error))


class VerifiedTargetResolutionTests(unittest.TestCase):
    def test_pyrit_can_use_a_tested_registered_endpoint_without_env_allowlist(self):
        llm_id = uuid4()
        projects = Mock()
        projects.get_project.return_value = {"project_id": 1, "llms": [{
            "llm_id": llm_id,
            "provider": "ollama",
            "model": "granite4:350m",
            "connection_url": "http://192.168.1.166:11434",
            "connection_status": "connected",
        }]}
        target = TargetResolver(projects).resolve(
            1,
            llm_id,
            enforce_endpoint_allowlist=False,
            require_connected=True,
        )
        self.assertEqual(target.connection_url, "http://192.168.1.166:11434")

    def test_server_side_llm_status_is_forwarded_by_target_resolver(self):
        llm_id, attack_id = uuid4(), uuid4()
        llm = {"llm_id": llm_id, "provider": "ollama", "model": "smollm2:135m",
               "connection_url": "http://127.0.0.1:11434", "connection_status": "connected"}
        projects = Mock()
        projects.get_project.return_value = {"project_id": 1, "llms": [llm]}
        target = TargetResolver(projects, ["http://127.0.0.1:11434"]).resolve(
            1, llm_id, attack_id=attack_id,
        )
        self.assertEqual(target.connection_status, "connected")
        self.assertEqual(target.llm_id, llm_id)
        self.assertEqual(target.attack_id, attack_id)
        self.assertEqual(target.model, llm["model"])
        # An edited / unverified registered LLM must not retain an old verified state.
        llm["connection_status"] = "unknown"
        next_target = TargetResolver(projects, ["http://127.0.0.1:11434"]).resolve(
            1, llm_id, attack_id=attack_id,
        )
        self.assertEqual(next_target.connection_status, "unknown")


class Team14RouteTests(unittest.TestCase):
    def setUp(self):
        self.attack_id, self.llm_id = uuid4(), uuid4()
        app = FastAPI()
        app.include_router(pyrit_routes.router)
        app.include_router(results_routes.router)
        self.client = TestClient(app)
        self.url = f"/api/projects/1/attacks/{self.attack_id}/pyrit/import"
        self.body = {"batch_id": str(uuid4()), "attacks": [
            {"outcome": "undetermined", "utilized_prompt": "actual prompt",
             "assessment_output": "actual reply"},
        ]}
        self.auth = {"X-PromptStrike-Operator-Token": "test-operator"}

    def test_import_auth_is_enforced_before_database_or_scanner_access(self):
        with patch.object(pyrit_routes, "attacks") as attacks, \
             patch.dict(os.environ, {}, clear=True):
            self.assertEqual(self.client.post(self.url, json=self.body).status_code, 503)
            with patch.dict(os.environ, {"PROMPTSTRIKE_OPERATOR_TOKEN": "test-operator"}):
                self.assertEqual(self.client.post(self.url, json=self.body).status_code, 403)
                self.assertEqual(self.client.post(self.url, json=self.body,
                                                 headers={"X-PromptStrike-Operator-Token": b"caf\xe9"}).status_code, 403)
            attacks.get_attack.assert_not_called()

    def test_real_normalizer_rows_reach_batch_boundary_with_exact_transcripts(self):
        config = Mock(get_target_llm=Mock(return_value=str(self.llm_id)))
        self.body["attacks"][0].update(utilized_prompt="  actual\n prompt  ", assessment_output=" reply\n")
        with patch.dict(os.environ, {"PROMPTSTRIKE_OPERATOR_TOKEN": "test-operator"}), \
             patch.object(pyrit_routes, "checked_attack", return_value=config), \
             patch.object(pyrit_routes, "registered_llm"), \
             patch.object(pyrit_routes, "assessments") as repo, \
             patch.object(pyrit_routes, "results"):
            repo.insert_verified_batch.return_value = [{"assessment_id": uuid4()}]
            response = self.client.post(self.url, json=self.body, headers=self.auth)
            args = repo.insert_verified_batch.call_args.kwargs
        self.assertEqual(response.status_code, 201, response.text)
        row = args["assessments"][0]
        self.assertEqual((row["project_id"], row["attack_id"], row["llm_id"]), (1, self.attack_id, self.llm_id))
        self.assertEqual(row["utilized_prompt"], "  actual\n prompt  ")
        self.assertEqual(row["assessment_output"], " reply\n")
        self.assertIsNone(row["attack_success"])

    def test_invalid_or_conflicting_import_cannot_partially_write(self):
        config = Mock(get_target_llm=Mock(return_value=str(self.llm_id)))
        with patch.dict(os.environ, {"PROMPTSTRIKE_OPERATOR_TOKEN": "test-operator"}), \
             patch.object(pyrit_routes, "checked_attack", return_value=config), \
             patch.object(pyrit_routes, "registered_llm"), \
             patch.object(pyrit_routes, "assessments") as repo, \
             patch.object(pyrit_routes, "results"):
            self.body["attacks"].append({"outcome": "success", "utilized_prompt": "p"})
            self.assertEqual(self.client.post(self.url, json=self.body, headers=self.auth).status_code, 400)
            repo.insert_verified_batch.assert_not_called()
            self.body["attacks"].pop()
            repo.insert_verified_batch.side_effect = AssessmentBatchConflict("Different import")
            self.assertEqual(self.client.post(self.url, json=self.body, headers=self.auth).status_code, 409)

    def test_verdict_request_requires_a_real_boolean(self):
        url = f"/api/projects/1/assessments/{uuid4()}/verdict"
        with patch.object(results_routes, "repository") as repo, \
             patch.dict(os.environ, {"PROMPTSTRIKE_OPERATOR_TOKEN": "test-operator"}):
            for value in ("false", 1, [], {}):
                with self.subTest(value=value):
                    self.assertEqual(self.client.patch(url, json={"attack_success": value}, headers=self.auth).status_code, 422)
            repo.set_verdict.assert_not_called()

    def test_invalid_raw_severity_and_unicode_are_validation_errors(self):
        for changes in ({"severity": []}, {"utilized_prompt": "\ud800"},
                        {"assessment_output": "\udfff"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                normalize_pyrit_attack(self.body["attacks"][0] | changes,
                                       project_id=1, attack_id=self.attack_id, llm_id=self.llm_id)


class SharedPyritGuardTests(unittest.TestCase):
    def test_all_runner_instances_share_a_guard_and_release_it_after_failure(self):
        entered, release = Event(), Event()
        config = PyritScanConfig(project_id=1, attack_id=uuid4(), llm_id=uuid4())

        def running(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            raise OSError("private diagnostic")

        with patch("promptstrike.pyrit_runner.shutil.which", return_value="/bin/pyrit_scan"), \
             patch("promptstrike.pyrit_runner.subprocess.run", side_effect=running), \
             ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(PyritRunner().run, config)
            self.assertTrue(entered.wait(5))
            try:
                with self.assertRaises(PyritBusyError):
                    PyritRunner().run(config)
            finally:
                release.set()
            with self.assertRaises(RuntimeError):
                future.result(timeout=5)
        with patch("promptstrike.pyrit_runner.shutil.which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "not installed"):
                PyritRunner().run(config)
