import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from promptstrike.api.attack import Attack
from promptstrike.api.attack_configuration import AttackConfiguration
from promptstrike.exploitation_tools_prompter import (
    AuthorizedTarget, ExploitationToolsPrompter, ToolExecutionError, ToolExecutionResult,
)
from promptstrike.garak_interfacer import GarakInterfacer
from promptstrike.manual_tool_prompter import ManualToolPrompter
from promptstrike.prompt_assessor import PromptAssessor
from promptstrike.prompt_template import PromptTemplate
from promptstrike.prompt_template_manager import PromptTemplateManager
from promptstrike.target_resolver import TargetResolver


class Assessments:
    def __init__(self):
        self.rows = []
        self.fail = False

    def insert_assessment(self, **values):
        if self.fail:
            raise RuntimeError("private database failure")
        row = {"assessment_id": uuid4(), **values}
        self.rows.append(row)
        return row

    def list_assessments(self, project_id):
        return self.rows


@contextmanager
def ollama(label, barrier=None, redirect=None, authorization=None):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_json(self, value):
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if authorization is not None:
                authorization.append(self.headers.get("Authorization"))
            requests.append(("GET", self.path))
            if redirect:
                self.send_response(302)
                self.send_header("Location", redirect)
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self.send_json({"models": [{"name": "tiny:latest"}]})

        def do_POST(self):
            if authorization is not None:
                authorization.append(self.headers.get("Authorization"))
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(("POST", body))
            if barrier:
                barrier.wait(timeout=4)
            self.send_json({"response": label + ":" + body["prompt"], "done": True})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


class PromptAssessorTests(unittest.TestCase):
    def setUp(self):
        self.first, self.second = uuid4(), uuid4()
        self.projects = Mock()
        self.rows = [
            {"llm_id": self.first, "provider": "ollama", "model": "tiny", "connection_url": "http://first:11434"},
            {"llm_id": self.second, "provider": "ollama", "model": "tiny", "connection_url": "http://second:11434"},
        ]
        self.projects.get_project.return_value = {"project_id": 7, "llms": self.rows}
        self.attacks = Mock()
        self.template_repository = Mock()
        self.templates = PromptTemplateManager(self.template_repository)
        self.assessments = Assessments()

    def attack(self, target=None, method="custom", prompt="  exact prompt\n", **selection):
        return Attack("Example", 7, prompt, AttackConfiguration(
            method, str(target or self.first), max_tokens=64 if method == "custom" else None,
            **selection,
        ), attack_id=str(uuid4()))

    def assessor(self, factories=None):
        return PromptAssessor(self.projects, self.attacks, self.assessments, self.templates,
                              factories, [row["connection_url"] for row in self.rows])

    def test_real_transport_uses_selected_endpoint_and_applies_token_limit(self):
        with ollama("first") as (first_url, first_requests), ollama("second") as (second_url, second_requests):
            self.rows[0]["connection_url"] = first_url
            self.rows[1]["connection_url"] = second_url
            attack = self.attack(self.second)
            self.attacks.get_attack.return_value = attack
            result = self.assessor().assess(7, attack.attack_id)
        self.assertEqual(first_requests, [])
        self.assertEqual(result["assessment_output"], "second:  exact prompt\n")
        self.assertEqual(result["llm_id"], str(self.second))
        self.assertEqual(result["execution_status"], "completed")
        self.assertEqual(result["assessment_status"], "recorded")
        self.assertIsNone(result["attack_success"])
        self.assertEqual(self.assessments.rows[0]["utilized_prompt"], "  exact prompt\n")
        body = next(value for method, value in second_requests if method == "POST")
        self.assertEqual(body, {"model": "tiny:latest", "prompt": "  exact prompt\n",
                                "stream": False, "options": {"num_predict": 64}})

    def test_simultaneous_attacks_keep_selected_hosts_and_outputs_together(self):
        barrier = threading.Barrier(2)
        with ollama("one", barrier) as (one, _), ollama("two", barrier) as (two, _):
            self.rows[0]["connection_url"], self.rows[1]["connection_url"] = one, two
            attacks = [self.attack(self.first, prompt="First"), self.attack(self.second, prompt="Second")]
            self.attacks.get_attack.side_effect = lambda project_id, identity: next(a for a in attacks if a.attack_id == identity)
            assessor = self.assessor()
            with ThreadPoolExecutor(max_workers=2) as workers:
                results = list(workers.map(lambda attack: assessor.assess(7, attack.attack_id), attacks))
        self.assertEqual([r["assessment_output"] for r in results], ["one:First", "two:Second"])
        self.assertEqual([r["llm_id"] for r in results], [str(self.first), str(self.second)])
        self.assertEqual(len(self.assessments.rows), 2)

    def test_server_supplied_key_is_transient_and_sent_on_all_model_calls(self):
        received_headers = []
        with ollama("authenticated", authorization=received_headers) as (url, _):
            self.rows[0]["connection_url"] = url
            result = self.assessor().run_assessment(self.attack(), api_key="private-operator-key")
        self.assertEqual(received_headers, ["Bearer private-operator-key"] * 3)
        self.assertEqual(result["execution_status"], "completed")
        self.assertNotIn("private-operator-key", json.dumps(result))
        self.assertNotIn("private-operator-key", json.dumps(self.assessments.rows, default=str))
        self.assertNotIn("Authorization", json.dumps(result))

    def test_saved_template_is_rendered_for_its_project_before_execution(self):
        template_id = uuid4()
        self.template_repository.get_template.return_value = PromptTemplate(
            "A {{entrypoint}} B", project_id=7, payload=["  payload  "],
        )
        adapter = Mock()
        adapter.execute.return_value = ToolExecutionResult("completed", "A   payload   B", "Actual answer")
        attack = self.attack(saved_template=str(template_id), use_project_template=True)
        self.attacks.get_attack.return_value = attack
        result = self.assessor({"custom": lambda: adapter}).assess(7, attack.attack_id)
        self.template_repository.get_template.assert_called_once_with(template_id, 7)
        self.assertEqual(adapter.execute.call_args.args[1], "A   payload   B")
        self.assertEqual(result["assessment_output"], "Actual answer")

    def test_missing_template_or_target_is_rejected_without_execution(self):
        adapter = Mock()
        self.template_repository.get_template.return_value = None
        attack = self.attack(saved_template=str(uuid4()))
        self.attacks.get_attack.return_value = attack
        with self.assertRaises(ToolExecutionError) as error:
            self.assessor({"custom": lambda: adapter}).assess(7, attack.attack_id)
        self.assertEqual(error.exception.status_code, 404)
        adapter.execute.assert_not_called()
        unknown = self.attack(uuid4())
        self.attacks.get_attack.return_value = unknown
        with self.assertRaises(ToolExecutionError):
            self.assessor({"custom": lambda: adapter}).assess(7, unknown.attack_id)
        adapter.execute.assert_not_called()

    def test_unapproved_endpoint_never_reaches_adapter(self):
        adapter = Mock()
        attack = self.attack()
        self.attacks.get_attack.return_value = attack
        assessor = PromptAssessor(self.projects, self.attacks, self.assessments, self.templates,
                                 {"custom": lambda: adapter}, ["http://other:11434"])
        with self.assertRaises(ToolExecutionError) as error:
            assessor.assess(7, attack.attack_id)
        self.assertEqual(error.exception.status_code, 403)
        adapter.execute.assert_not_called()

    def test_saved_template_payload_mismatch_prevents_execution(self):
        template_id = uuid4()
        self.template_repository.get_template.return_value = PromptTemplate(
            "Before {{entrypoint}}", project_id=7,
        )
        attack = self.attack(saved_template=str(template_id), use_project_template=True)
        self.attacks.get_attack.return_value = attack
        adapter = Mock()
        with self.assertRaises(ToolExecutionError) as error:
            self.assessor({"custom": lambda: adapter}).assess(7, attack.attack_id)
        self.assertEqual(error.exception.code, "invalid_template")
        self.assertEqual(error.exception.status_code, 400)
        adapter.execute.assert_not_called()
        self.assertEqual(self.assessments.rows, [])

    def test_redirect_cannot_escape_approved_endpoint(self):
        with ollama("unapproved") as (unapproved, received):
            with ollama("approved", redirect=unapproved + "/api/tags") as (approved, _):
                self.rows[0]["connection_url"] = approved
                attack = self.attack()
                self.attacks.get_attack.return_value = attack
                result = self.assessor().assess(7, attack.attack_id)
        self.assertEqual(received, [])
        self.assertEqual(result["execution_status"], "failed")
        self.assertIsNone(result["assessment_output"])

    def test_failure_and_save_error_never_create_a_verdict_or_rerun(self):
        adapter = Mock()
        adapter.execute.return_value = ToolExecutionResult(
            "timed_out", "Actual requested prompt", error={"code": "target_timeout", "message": "Timed out", "status_code": 504},
        )
        attack = self.attack()
        self.attacks.get_attack.return_value = attack
        self.assessments.fail = True
        result = self.assessor({"custom": lambda: adapter}).assess(7, attack.attack_id)
        self.assertEqual(result["execution_status"], "timed_out")
        self.assertEqual(result["assessment_status"], "not_saved")
        self.assertIsNone(result["attack_success"])
        self.assertNotIn("private", json.dumps(result))
        adapter.execute.assert_called_once()

    def test_garak_aggregate_is_returned_without_inventing_prompt_assessment(self):
        service = Mock()
        scan = {"status": "finished", "scan_id": uuid4().hex,
                "evaluations": [{"passed": 8, "failed": 0, "total": 8}], "output": {"report": "scan.report.jsonl"}}
        service.execute.return_value.to_dict.return_value = scan
        attack = self.attack(method="garak")
        self.attacks.get_attack.return_value = attack
        result = self.assessor({"garak": lambda: GarakInterfacer(service)}).assess(7, attack.attack_id)
        self.assertEqual(result["assessment_status"], "awaiting_verified_import")
        self.assertIsNone(result["utilized_prompt"])
        self.assertIsNone(result["assessment_output"])
        self.assertIsNone(result["attack_success"])
        self.assertEqual(self.assessments.rows, [])
        request, target = service.execute.call_args.args
        self.assertEqual(target.base_url, "http://first:11434")
        self.assertEqual(request.target_id, str(self.first))

    def test_verified_output_copy_ignores_failed_and_unassessed_attempts(self):
        self.assessments.rows = [
            {"llm_id": self.first, "execution_status": "completed", "attack_success": True},
            {"llm_id": self.first, "execution_status": "failed", "attack_success": None},
            {"llm_id": self.first, "execution_status": "completed", "attack_success": None},
        ]
        assessor = self.assessor()
        output = assessor.get_assessment_output(7)
        self.assertEqual(output, {str(self.first): True})
        output[str(self.first)] = False
        self.assertEqual(assessor.get_assessment_output(7), {str(self.first): True})


class SharedToolTests(unittest.TestCase):
    def test_garak_guard_rejects_overlapping_runs_and_releases_after_failure(self):
        from promptstrike.garak_interfacer import scan_lock as capacity
        from promptstrike.garak.garak_service import GarakError
        service = Mock()
        adapter = GarakInterfacer(service)
        target = AuthorizedTarget(7, uuid4(), "ollama", "tiny", "http://approved:11434")
        self.assertTrue(capacity.acquire(blocking=False))
        try:
            result = adapter.execute(target)
            self.assertEqual(result.error["code"], "scanner_busy")
            self.assertEqual(result.error["status_code"], 429)
            service.execute.assert_not_called()
        finally:
            capacity.release()
        service.execute.side_effect = GarakError("runtime_error", "Garak could not start.")
        result = adapter.execute(target)
        self.assertEqual(result.error["code"], "runtime_error")
        self.assertTrue(capacity.acquire(blocking=False))
        capacity.release()

    def test_flags_are_copied_deduplicated_and_rejected_before_connection(self):
        service = Mock()
        adapter = GarakInterfacer(service)
        data = {"probes": ["encoding.InjectBase64", "encoding.InjectBase64"]}
        result = adapter.configure_flags(data)
        self.assertEqual(result["probes"], ["encoding.InjectBase64"])
        data["probes"].append("unknown")
        result["probes"].append("unknown")
        self.assertEqual(adapter.flags["probes"], ["encoding.InjectBase64"])
        with self.assertRaises(ToolExecutionError):
            adapter.configure_flags({"model": "unapproved override"})
        service.verify_runtime.assert_not_called()

    def test_key_is_honestly_unsupported_for_a_tool_without_an_auth_connector(self):
        service = Mock()
        adapter = GarakInterfacer(service)
        target = AuthorizedTarget(7, uuid4(), "ollama", "tiny", "http://approved:11434")
        result = adapter.execute(target, "Prompt", api_key="private-key")
        self.assertEqual(result.error["code"], "unsupported_auth")
        self.assertNotIn("private-key", json.dumps(result.error))
        self.assertFalse(adapter.connection_status)
        service.verify_runtime.assert_not_called()

    def test_invalid_unicode_and_control_options_fail_before_connection(self):
        adapter = ManualToolPrompter(client_factory=Mock())
        target = AuthorizedTarget(7, uuid4(), "ollama", "tiny", "http://approved:11434")
        with self.assertRaises(ToolExecutionError):
            adapter.execute(target, "\ud800")
        with self.assertRaises(ToolExecutionError):
            adapter.execute(target, "Text\x00with NUL")
        with self.assertRaises(ToolExecutionError):
            adapter.execute(target, "Prompt", {"connection_url": "http://other"})
        adapter.client_factory.assert_not_called()

    def test_authenticated_connection_requires_a_nonempty_key(self):
        factory = Mock()
        adapter = ManualToolPrompter(factory)
        target = AuthorizedTarget(7, uuid4(), "ollama", "tiny", "http://approved:11434")
        for key in ("", None, 123):
            with self.subTest(key=key), self.assertRaises(ToolExecutionError) as error:
                adapter.establish_connection_with_api_key(target, key)
            self.assertEqual(error.exception.code, "invalid_auth")
        factory.assert_not_called()

    def test_nul_model_output_becomes_a_failed_attempt_with_safe_error(self):
        client = Mock()
        client._request.return_value = {"models": []}
        client.send.return_value = "private\x00model output"
        adapter = ManualToolPrompter(Mock(return_value=client))
        target = AuthorizedTarget(7, uuid4(), "ollama", "tiny", "http://approved:11434")
        result = adapter.execute(target, "Actual prompt")
        self.assertEqual(result.execution_status, "failed")
        self.assertEqual(result.utilized_prompt, "Actual prompt")
        self.assertIsNone(result.assessment_output)
        self.assertEqual(result.error["status_code"], 502)
        self.assertNotIn("private", json.dumps(result.error))

    def test_v1_keeps_shared_approval_and_manual_restriction_but_garak_accepts_api_prefix(self):
        llm_id = uuid4()
        projects = Mock()
        projects.get_project.return_value = {"llms": [{"llm_id": llm_id, "provider": "ollama",
                                                      "model": "tiny", "connection_url": "http://approved:11434/v1"}]}
        with self.assertRaises(ToolExecutionError) as error:
            TargetResolver(projects, ["http://approved:11434"]).resolve(7, llm_id)
        self.assertEqual(error.exception.status_code, 403)
        target = TargetResolver(projects, ["http://approved:11434/v1/"]).resolve(7, llm_id)
        self.assertEqual(target.connection_url, "http://approved:11434/v1")
        factory = Mock()
        service = Mock()
        result = ManualToolPrompter(factory).execute(target, 'Prompt')
        self.assertEqual(result.error['code'], 'unsupported_endpoint')
        factory.assert_not_called()
        GarakInterfacer(service).establish_connection(target)
        service.verify_runtime.assert_called_once()

    def test_target_membership_and_url_forms_are_checked(self):
        projects = Mock()
        llm_id = uuid4()
        for url in ("file:///private", "http://name:secret@approved:11434", "http://approved:11434/path", "http://approved:11434?next=other"):
            with self.subTest(url=url):
                projects.get_project.return_value = {"llms": [{"llm_id": llm_id, "provider": "ollama", "model": "tiny", "connection_url": url}]}
                with self.assertRaises(ToolExecutionError):
                    TargetResolver(projects, ["http://approved:11434"]).resolve(7, llm_id)
