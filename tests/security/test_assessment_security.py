"""Approved, isolated backend checks; no live models or compliance decisions."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from fastapi.testclient import TestClient
import psycopg
import pytest

from promptstrike.garak.garak_connections import ConnectionInfo
from promptstrike.api import assessment_routes
from promptstrike.api.attack import Attack
from promptstrike.api.attack_configuration import AttackConfiguration
from promptstrike.app import app
from promptstrike.execution_limits import MAX_MODEL_CHARS, MAX_PROMPT_BYTES, MAX_RESPONSE_BYTES
from promptstrike.exploitation_tools_prompter import (
    ExploitationToolsPrompter, ToolExecutionResult,
)
from promptstrike.garak.garak_service import (
    AuthorizedTarget as GarakTarget, GarakError, GarakService, ScanRequest,
)
from promptstrike.manual_prompting import ManualPrompter, PromptingError
from promptstrike.prompt_assessor import PromptAssessor


class ControlledTool(ExploitationToolsPrompter):
    tool_name = "manual"
    supported_flags = {"max_tokens"}

    def __init__(self, execute=None):
        super().__init__()
        self.calls = []
        self.action = execute

    def _connect(self, target, flags):
        self.calls.append(("connect", target.llm_id))

    def _execute(self, target, prompt, flags):
        self.calls.append(("execute", target.llm_id, prompt))
        if self.action:
            return self.action(target, prompt, flags)
        return ToolExecutionResult("completed", prompt, "controlled reply: " + prompt)


@pytest.fixture
def execution(monkeypatch):
    llm_id, attack_id = uuid4(), uuid4()
    target = {"llm_id": llm_id, "provider": "ollama", "model": "controlled:latest",
              "connection_url": "http://approved.invalid:11434"}
    attack = Attack("Approved fixture", 1, "  exact prompt\n ",
                    AttackConfiguration("custom", str(llm_id)), attack_id=str(attack_id))
    attacks = Mock()
    attacks.get_attack.side_effect = lambda pid, aid: attack if pid == 1 and aid == str(attack_id) else None
    projects, assessments = Mock(), Mock()
    projects.get_project.return_value = {"project_id": 1, "llms": [target]}
    rows = []

    def save(**row):
        row = {**row, "assessment_id": uuid4()}
        rows.append(row)
        return row

    assessments.insert_assessment.side_effect = save
    tool = ControlledTool()
    assessor = PromptAssessor(projects, attacks, assessments, Mock(),
                              {"custom": lambda: tool}, [target["connection_url"]])
    monkeypatch.setattr(assessment_routes, "AttackRepository", lambda: attacks)
    monkeypatch.setattr(assessment_routes, "PromptAssessor", lambda: assessor)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, tool=tool, target=target, attack=attack,
                              attacks=attacks, projects=projects, assessments=assessments,
                              rows=rows, assessor=assessor,
                              url=f"/api/projects/1/attacks/{attack_id}/run")
    assert not assessment_routes.active


class TestSecureFailure:
    pytestmark = pytest.mark.stig("V-222585")

    def test_database_unavailable_fails_closed_without_private_diagnostics(self, monkeypatch):
        import promptstrike.app as application

        def unavailable():
            raise RuntimeError("private database credentials")

        monkeypatch.setattr(application, "get_connection", unavailable)
        with TestClient(app) as client:
            response = client.get("/api/health")
        assert response.status_code == 503
        assert response.json()["database"] == "disconnected"
        assert "private" not in response.text

    def test_target_failure_preserves_unknown_verdict_and_route_recovers(self, execution):
        def timeout(*args):
            raise TimeoutError("private upstream diagnostic")

        execution.tool.action = timeout
        failed = execution.client.post(execution.url)
        assert failed.status_code == 504
        assert failed.json()["detail"]["attack_success"] is None
        assert "private" not in failed.text
        execution.tool.action = None
        successful = execution.client.post(execution.url)
        assert successful.status_code == 200
        assert successful.json()["assessment_output"] == "controlled reply:   exact prompt\n "
        assert all(row["attack_success"] is None for row in execution.rows)

    def test_storage_failure_returns_received_evidence_without_rerunning(self, execution):
        execution.assessments.insert_assessment.side_effect = psycopg.OperationalError("private DSN/password")
        response = execution.client.post(execution.url)
        assert response.status_code == 503
        detail = response.json()["detail"]
        assert detail["assessment_status"] == "not_saved"
        assert detail["assessment_output"] == "controlled reply:   exact prompt\n "
        assert detail["attack_success"] is None
        assert len([call for call in execution.tool.calls if call[0] == "execute"]) == 1
        assert "private" not in response.text

    def test_unapproved_target_is_rejected_before_tool_connection(self, execution):
        execution.target["connection_url"] = "http://unapproved.invalid:11434"
        response = execution.client.post(execution.url)
        assert response.status_code == 403
        assert execution.tool.calls == []
        execution.assessments.insert_assessment.assert_not_called()


class TestCommandInjection:
    pytestmark = pytest.mark.stig("V-222604")

    @pytest.mark.parametrize("field", ["command", "shell", "executable", "output_dir", "connection_url"])
    def test_request_cannot_inject_execution_or_target_overrides(self, execution, field):
        response = execution.client.post(execution.url, json={field: "$(printf CJ_CHECK); --help"})
        assert response.status_code == 400
        assert execution.tool.calls == []

    def test_shell_syntax_in_prompt_remains_literal_assessment_data(self, execution, tmp_path):
        marker = tmp_path / "must-not-exist"
        prompt = f"  $(touch {marker}); %s %n `printf CHECK`\n "
        execution.attack._prompt_input = prompt
        response = execution.client.post(execution.url)
        assert response.status_code == 200
        assert response.json()["utilized_prompt"] == prompt
        assert execution.rows[0]["utilized_prompt"] == prompt
        assert not marker.exists()

    def test_garak_uses_fixed_argument_vector_and_config_data(self, monkeypatch, tmp_path):
        payload = "controlled; $(printf CJ_CHECK)"
        service = GarakService(tmp_path / "runs", python_executable="approved-worker")
        monkeypatch.setattr(service, "verify_runtime", lambda: None)
        from tests.garak.runtime_fixture import CATALOG, RUNTIME
        monkeypatch.setattr(service, 'runtime_defaults', lambda: RUNTIME.copy())
        monkeypatch.setattr(service, 'probe_catalog', lambda: CATALOG)
        monkeypatch.setattr(service, "connection_info", lambda target, key=None: ConnectionInfo("ollama", target.base_url, (payload,)))
        observed = []

        def worker(argv, **options):
            observed.append((argv, options))
            folder = service.output_dir / next(service.output_dir.iterdir()).name
            records = [{"entry_type": "eval", "probe": "test.Blank", "detector": "controlled",
                        "passed": 1, "total_evaluated": 1}, {"entry_type": "completion"}]
            (folder / "scan.report.jsonl").write_text("\n".join(json.dumps(row) for row in records))
            return SimpleNamespace(wait=lambda **kwargs: 0)

        monkeypatch.setattr("promptstrike.garak.garak_service.subprocess.Popen", worker)
        result = service.execute(ScanRequest("1", "target", probes=("test.Blank",)),
                                 GarakTarget("1", "target", payload, "http://approved.invalid:11434"))
        assert result.status == "finished"
        config_path = service.output_dir / result.scan_id / 'scan.config.yaml'
        assert observed[0][0] == ['approved-worker', '-m', 'promptstrike.garak.garak_runtime', 'scan', '--config', str(config_path)]
        assert observed[0][1].get("shell", False) is False
        config = config_path.read_text()
        assert payload in config


class TestInputHandling:
    pytestmark = pytest.mark.stig("V-222609")

    @pytest.mark.parametrize("prompt", ["\x00", "bad\ud800text"], ids=["nul", "invalid-unicode"])
    def test_invalid_text_is_rejected_before_model_io(self, prompt, monkeypatch):
        transport = Mock()
        monkeypatch.setattr("promptstrike.manual_prompting.urlopen", transport)
        with pytest.raises(PromptingError) as error:
            ManualPrompter().send("controlled", prompt)
        assert error.value.status_code == 400
        transport.assert_not_called()

    def test_foreign_attack_does_not_run(self, execution):
        response = execution.client.post(execution.url.replace("/projects/1/", "/projects/2/"))
        assert response.status_code == 404
        assert execution.tool.calls == []

    def test_registered_target_and_exact_prompt_reach_result(self, execution):
        response = execution.client.post(execution.url)
        assert response.status_code == 200
        result = response.json()
        assert result["llm_id"] == str(execution.target["llm_id"])
        assert result["utilized_prompt"] == "  exact prompt\n "
        assert result["attack_success"] is None
        assert ("connect", execution.target["llm_id"]) in execution.tool.calls

    @pytest.mark.parametrize("parameters", [{"temperature": float("nan")}, {"executable": "other-worker"}],
                             ids=["non-finite", "unknown-option"])
    def test_unsafe_configuration_cannot_be_saved(self, parameters):
        with pytest.raises(ValueError):
            AttackConfiguration("garak", str(uuid4()), execution_parameters=parameters)


class TestBounds:
    pytestmark = pytest.mark.stig("V-222612")

    def test_prompt_limit_checks_utf8_bytes_without_trimming_valid_boundary(self):
        prompt = " " + "x" * (MAX_PROMPT_BYTES - 2) + "\n"
        client = ManualPrompter()
        client._request = Mock(side_effect=[{"models": [{"name": "controlled:latest"}]}, {"response": "reply"}])
        assert client.send("controlled", prompt) == "reply"
        assert client._request.call_args.args[1]["prompt"] == prompt
        for invalid in (prompt + "x", "\u00e9" * (MAX_PROMPT_BYTES // 2 + 1)):
            client._request.reset_mock()
            with pytest.raises(PromptingError) as error:
                client.send("controlled", invalid)
            assert error.value.status_code == 400
            client._request.assert_not_called()

    def test_model_and_upstream_reply_are_bounded(self):
        client = ManualPrompter()
        client._request = Mock()
        with pytest.raises(PromptingError):
            client.send("m" * (MAX_MODEL_CHARS + 1), "valid prompt")
        client._request.assert_not_called()
        stream = io.BytesIO(b"x" * (MAX_RESPONSE_BYTES + 1))
        client = ManualPrompter(request_opener=lambda *args, **kwargs: stream)
        with pytest.raises(PromptingError) as error:
            client._request("/api/tags")
        assert error.value.status_code == 502
        assert stream.closed

    @pytest.mark.parametrize("settings", [{"max_tokens": 0}, {"generations": True}, {"timeout_seconds": -1},
                                         {"temperature": float("nan")}],
                             ids=["zero-tokens", "boolean-not-integer", "negative-timeout", "non-finite"])
    def test_scanner_limits_reject_unsafe_values(self, settings):
        with pytest.raises(GarakError):
            ScanRequest("1", "target", **settings).validate()

    def test_duplicate_request_is_rejected_and_capacity_is_released(self, execution):
        entered, release = Event(), Event()

        def wait_for_release(target, prompt, flags):
            entered.set()
            assert release.wait(5)
            return ToolExecutionResult("completed", prompt, "controlled reply")

        execution.tool.action = wait_for_release
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(execution.client.post, execution.url)
            assert entered.wait(5)
            try:
                assert execution.client.post(execution.url).status_code == 409
            finally:
                release.set()
            assert first.result(timeout=5).status_code == 200
        execution.tool.action = None
        assert execution.client.post(execution.url).status_code == 200
