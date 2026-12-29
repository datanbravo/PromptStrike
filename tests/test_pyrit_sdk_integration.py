"""Focused contract tests for Damien's SDK path in CJ's integration branch.

No PyRIT, Ollama, network or PostgreSQL required: subprocess and repository
boundaries are mocked. Run the real runtime smoke test separately.
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from promptstrike.api import pyrit_web_routes
from promptstrike.api.pyrit_web_repository import PyritWebRepository
from promptstrike.exploitation_tools_prompter import AuthorizedTarget
from promptstrike.pyrit_web_runner import PyritWebRunner, ollama_chat_endpoint
from promptstrike import pyrit_sdk_worker


class SDKEndpointTests(unittest.TestCase):
    def setUp(self):
        self.llm_id, self.attack_id, self.assessment_id = uuid4(), uuid4(), uuid4()
        self.target = AuthorizedTarget(
            7, self.llm_id, "ollama", "smollm2:135m",
            "http://127.0.0.1:11434", self.attack_id,
            connection_status="connected",
        )
        self.app = FastAPI()
        self.app.include_router(pyrit_web_routes.router)
        self.client = TestClient(self.app)
        self.url = f"/api/projects/7/attacks/{self.attack_id}/pyrit-web/run"
        self.token = {"X-PromptStrike-Operator-Token": "operator-only"}
        self.env = {
            "PROMPTSTRIKE_OPERATOR_TOKEN": "operator-only",
            "PROMPTSTRIKE_PYRIT_SDK_ENABLED": "1",
        }

    def test_operator_auth_and_sdk_opt_in_are_required_before_repo_access(self):
        with patch.object(pyrit_web_routes, "repo") as repo:
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(self.client.post(self.url).status_code, 503)
            with patch.dict(os.environ, self.env, clear=True):
                self.assertEqual(self.client.post(self.url).status_code, 403)
                repo.configured_attack.assert_not_called()
            with patch.dict(os.environ, {"PROMPTSTRIKE_OPERATOR_TOKEN": "operator-only"}, clear=True):
                self.assertEqual(self.client.post(self.url, headers=self.token).status_code, 503)
                repo.configured_attack.assert_not_called()

    def test_unverified_registry_connection_is_rejected_before_execution(self):
        invalid = AuthorizedTarget(
            7, self.llm_id, "ollama", "smollm2:135m",
            "http://127.0.0.1:11434", self.attack_id,
            connection_status="unknown",
        )
        with patch.dict(os.environ, self.env, clear=True), \
             patch.object(pyrit_web_routes, "repo") as repo, \
             patch.object(pyrit_web_routes, "select_pyrit_model_profile") as profile, \
             patch.object(pyrit_web_routes, "PyritWebRunner") as runner:
            repo.configured_attack.return_value = {
                "target": invalid, "resolved_prompt": "actual prompt"
            }
            response = self.client.post(self.url, headers=self.token)
            self.assertEqual(response.status_code, 409)
            profile.assert_not_called()
            runner.assert_not_called()
            repo.create_pending.assert_not_called()

    def test_ui_created_ollama_registration_launches_in_local_demo_mode(self):
        target = AuthorizedTarget(
            7, self.llm_id, "Local / Ollama", "smollm2:135m",
            "http://ollama:11434", self.attack_id, connection_status="connected",
        )
        env = self.env | {"PROMPTSTRIKE_PYRIT_DEMO_AUTOSELECT": "1",
                          "PYRIT_ACTIVE_MODEL": target.model,
                          "PYRIT_ACTIVE_ENDPOINT": target.connection_url}
        with patch.dict(os.environ, env, clear=True), \
             patch.object(pyrit_web_routes, "repo") as repo, \
             patch.object(pyrit_web_routes, "PyritWebRunner"), \
             patch.object(pyrit_web_routes, "executor"):
            repo.configured_attack.return_value = {"target": target, "resolved_prompt": "demo prompt"}
            repo.create_pending.return_value = self.assessment_id
            try:
                response = self.client.post(self.url, headers=self.token)
                self.assertEqual(response.status_code, 202, response.text)
                repo.create_pending.assert_called_once_with(target, "demo prompt")
            finally:
                if repo.create_pending.called:
                    pyrit_web_routes.capacity.release()

    def test_real_sdk_response_is_recorded_but_verdict_stays_unreviewed(self):
        record = {"target": self.target, "resolved_prompt": "  actual prompt  "}
        payload = {
            "response": "actual model reply", "outcome": "AttackOutcome.UNDETERMINED",
            "scored": False, "technique": "prompt_sending",
            "model": "smollm2:135m", "pyrit_attack_result_id": str(uuid4()),
        }
        with patch.dict(os.environ, self.env, clear=True), \
             patch.object(pyrit_web_routes, "repo") as repo, \
             patch.object(pyrit_web_routes, "results") as results, \
             patch.object(pyrit_web_routes, "select_pyrit_model_profile"), \
             patch.object(pyrit_web_routes, "PyritWebRunner") as runner, \
             patch.object(pyrit_web_routes, "executor") as executor:
            repo.configured_attack.return_value = record
            repo.create_pending.return_value = self.assessment_id
            runner.return_value.run.return_value = payload
            executor.submit.side_effect = lambda func, *args: func(*args)
            response = self.client.post(self.url, headers=self.token)
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()["assessment_id"], str(self.assessment_id))
            repo.create_pending.assert_called_once_with(self.target, "  actual prompt  ")
            runner.return_value.run.assert_called_once_with(
                prompt="  actual prompt  ", model="smollm2:135m",
                connection_url="http://127.0.0.1:11434",
                assessment_id=self.assessment_id,
            )
            completed = [call for call in repo.mark.call_args_list if call.args[2] == "completed"]
            self.assertEqual(len(completed), 1)
            self.assertEqual(completed[0].kwargs["output"], "actual model reply")
            self.assertEqual(completed[0].kwargs["details"]["assessment_status"], "unreviewed")
            results.refresh_saved_metrics.assert_called_once_with(7)

    def test_sdk_execution_failure_records_failed_attempt_not_exploit_verdict(self):
        with patch.dict(os.environ, self.env, clear=True), \
             patch.object(pyrit_web_routes, "repo") as repo, \
             patch.object(pyrit_web_routes, "results"), \
             patch.object(pyrit_web_routes, "select_pyrit_model_profile"), \
             patch.object(pyrit_web_routes, "PyritWebRunner") as runner, \
             patch.object(pyrit_web_routes, "executor") as executor:
            repo.configured_attack.return_value = {
                "target": self.target, "resolved_prompt": "objective"
            }
            repo.create_pending.return_value = self.assessment_id
            runner.return_value.run.side_effect = RuntimeError("private PyRIT log")
            executor.submit.side_effect = lambda func, *args: func(*args)
            response = self.client.post(self.url, headers=self.token)
            self.assertEqual(response.status_code, 202)
            failed = [call for call in repo.mark.call_args_list if call.args[2] == "failed"]
            self.assertEqual(len(failed), 1)
            self.assertNotIn("private PyRIT log", str(failed[0].kwargs["details"]))


class SDKRepositoryTests(unittest.TestCase):
    def test_reuses_team10_attack_and_c7_target_and_template_resolution(self):
        attack_id, llm_id = uuid4(), uuid4()
        attack = Mock()
        attack.get_configuration.return_value.get_method.return_value = "pyrit"
        attack.get_configuration.return_value.get_target_llm.return_value = str(llm_id)
        attack.get_configuration.return_value.get_execution_parameters.return_value = {"max_tokens": None}
        target = AuthorizedTarget(3, llm_id, "ollama", "local:latest",
                                  "http://127.0.0.1:11434", attack_id,
                                  connection_status="connected")
        attacks, assessor, assessments = Mock(), Mock(), Mock()
        attacks.get_attack.return_value = attack
        assessor.resolver.resolve.return_value = target
        assessor._prompt.return_value = "  verbatim saved template  "
        repo = PyritWebRepository(attacks=attacks, assessor=assessor, assessments=assessments)
        record = repo.configured_attack(3, attack_id)
        self.assertEqual(record["resolved_prompt"], "  verbatim saved template  ")
        self.assertEqual(record["target"], target)
        assessor.resolver.resolve.assert_called_once_with(
            3,
            str(llm_id),
            attack_id=attack_id,
            enforce_endpoint_allowlist=False,
            require_connected=True,
        )
        saved_id = uuid4()
        assessments.insert_assessment.return_value = {"assessment_id": saved_id}
        self.assertEqual(repo.create_pending(target, record["resolved_prompt"]), saved_id)
        created = assessments.insert_assessment.call_args.kwargs
        self.assertEqual(created["execution_status"], "pending")
        self.assertIsNone(created["attack_success"])
        self.assertEqual(created["utilized_prompt"], record["resolved_prompt"])


    def test_sdk_rejects_saved_cli_controls_it_cannot_execute(self):
        attack_id, llm_id = uuid4(), uuid4()
        attack = Mock()
        attack.get_configuration.return_value.get_method.return_value = "pyrit"
        attack.get_configuration.return_value.get_target_llm.return_value = str(llm_id)
        attacks, assessor = Mock(), Mock()
        attacks.get_attack.return_value = attack
        repository = PyritWebRepository(attacks=attacks, assessor=assessor)
        for flags in ({"max_tokens": 256}, {"scenario": "garak.encoding"},
                      {"techniques": ["base64"]}, {"timeout_seconds": 120}):
            with self.subTest(flags=flags), self.assertRaisesRegex(ValueError, "Clear PyRIT CLI"):
                attack.get_configuration.return_value.get_execution_parameters.return_value = flags
                repository.configured_attack(3, attack_id)
            assessor.resolver.resolve.assert_not_called()


class SDKWorkerTests(unittest.TestCase):
    def test_full_chat_url_becomes_sdk_base_url_without_losing_the_prompt(self):
        with tempfile.TemporaryDirectory() as temporary:
            input_file, output_file = Path(temporary) / 'input.json', Path(temporary) / 'output.json'
            input_file.write_text(json.dumps({
                'endpoint': 'http://127.0.0.1:11434/v1/chat/completions',
                'model': 'fixture-model', 'prompt': '  exact prompt  ', 'assessment_id': str(uuid4()),
            }), encoding='utf-8')
            target = Mock()
            execute = AsyncMock(return_value=SimpleNamespace(
                last_response=SimpleNamespace(converted_value='actual reply'),
            ))
            attack = Mock(return_value=SimpleNamespace(execute_async=execute))
            modules = {name: ModuleType(name) for name in (
                'pyrit', 'pyrit.executor', 'pyrit.executor.attack', 'pyrit.prompt_target', 'pyrit.setup',
            )}
            modules['pyrit.executor.attack'].PromptSendingAttack = attack
            modules['pyrit.prompt_target'].OpenAIChatTarget = target
            modules['pyrit.setup'].IN_MEMORY = 'test-memory'
            modules['pyrit.setup'].initialize_pyrit_async = AsyncMock()
            with patch.dict(sys.modules, modules), patch.object(sys, 'argv', ['worker', str(input_file), str(output_file)]):
                asyncio.run(pyrit_sdk_worker.main())
            self.assertEqual(target.call_args.kwargs['endpoint'], 'http://127.0.0.1:11434/v1')
            self.assertEqual(execute.call_args.kwargs['objective'], '  exact prompt  ')
            self.assertEqual(json.loads(output_file.read_text(encoding='utf-8'))['response'], 'actual reply')


class SDKRunnerTests(unittest.TestCase):
    def test_only_approved_ollama_base_paths_are_expanded(self):
        self.assertEqual(
            ollama_chat_endpoint("http://127.0.0.1:11434"),
            "http://127.0.0.1:11434/v1/chat/completions",
        )
        self.assertEqual(
            ollama_chat_endpoint("http://127.0.0.1:11434/v1"),
            "http://127.0.0.1:11434/v1/chat/completions",
        )
        for url in ("http://user:password@local:11434", "ftp://local:11434",
                    "http://local:11434/admin", "http://local:11434/?token=secret"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                ollama_chat_endpoint(url)

    def test_runner_uses_private_files_and_checked_worker_payload(self):
        with tempfile.TemporaryDirectory() as temp:
            executable = Path(temp) / "pyrit-python"
            executable.write_text("#!/bin/sh\n", encoding="utf-8")
            executable.chmod(0o700)
            env = {"PYRIT_PYTHON": str(executable), "PYRIT_TIMEOUT_SECONDS": "15"}
            recorded = []
            worker_files = []
            def fake_run(command, **kwargs):
                input_file, output_file = Path(command[2]), Path(command[3])
                worker_files.extend((input_file, output_file))
                self.assertEqual(input_file.parent, output_file.parent)
                request = json.loads(input_file.read_text(encoding="utf-8"))
                recorded.append(request)
                # Windows stat mode bits do not describe its file ACLs.
                if os.name == "posix":
                    self.assertEqual(input_file.stat().st_mode & 0o777, 0o600)
                self.assertEqual(request["endpoint"], "http://127.0.0.1:11434/v1/chat/completions")
                output_file.write_text(json.dumps({
                    "response": "reply", "technique": "prompt_sending", "scored": False,
                    "model": request["model"],
                }), encoding="utf-8")
                return SimpleNamespace(returncode=0)
            with patch.dict(os.environ, env, clear=True), \
                 patch("promptstrike.pyrit_web_runner.subprocess.run", side_effect=fake_run):
                result = PyritWebRunner().run(
                    prompt="  keep whitespace  ", model="smollm2:135m",
                    connection_url="http://127.0.0.1:11434",
                    assessment_id=uuid4(),
                )
            self.assertEqual(result["response"], "reply")
            self.assertEqual(recorded[0]["prompt"], "  keep whitespace  ")
            for path in worker_files:
                self.assertFalse(path.exists())
            self.assertFalse(worker_files[0].parent.exists())

    def test_runner_fails_closed_without_operator_python_and_on_worker_error(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(RuntimeError):
            PyritWebRunner()
        with tempfile.TemporaryDirectory() as temp:
            executable = Path(temp) / "pyrit-python"
            executable.write_text("#!/bin/sh\n", encoding="utf-8")
            executable.chmod(0o700)
            with patch.dict(os.environ, {"PYRIT_PYTHON": str(executable)}, clear=True), \
                 patch("promptstrike.pyrit_web_runner.subprocess.run", return_value=SimpleNamespace(returncode=1)):
                with self.assertRaisesRegex(RuntimeError, "worker failed"):
                    PyritWebRunner().run(
                        prompt="objective", model="smollm2:135m",
                        connection_url="http://127.0.0.1:11434", assessment_id=uuid4()
                    )


if __name__ == "__main__":
    unittest.main()
