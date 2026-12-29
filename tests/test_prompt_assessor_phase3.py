import io
import json
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest

from promptstrike.execution_limits import (
    MAX_MODEL_CHARS, MAX_PARAMETERS_BYTES, MAX_PROMPT_BYTES, MAX_RESPONSE_BYTES,
)
from promptstrike.exploitation_tools_prompter import (
    AuthorizedTarget, ExploitationToolsPrompter, ToolExecutionError, ToolExecutionResult,
)
from promptstrike.manual_prompting import ManualPrompter, PromptingError


def target():
    return AuthorizedTarget(7, uuid4(), "ollama", "tiny", "http://approved:11434", uuid4())


def response(value):
    return io.BytesIO(json.dumps(value).encode("utf-8"))


class EchoTool(ExploitationToolsPrompter):
    tool_name = "manual"
    supported_flags = frozenset({"note"})

    def __init__(self):
        super().__init__()
        self.calls = []
        self.failure = None

    def _connect(self, target, flags):
        self.calls.append(("connect", flags))

    def _execute(self, target, prompt, flags):
        self.calls.append(("execute", prompt, flags))
        if self.failure is not None:
            raise self.failure
        return ToolExecutionResult("completed", prompt, "Actual output")


@pytest.mark.parametrize("model,prompt", [
    ("m" * (MAX_MODEL_CHARS + 1), "Prompt"),
    ("tiny", "p" * (MAX_PROMPT_BYTES + 1)),
    ("tiny", "\u00e9" * (MAX_PROMPT_BYTES // 2 + 1)),
    ("tiny\x00model", "Prompt"),
    ("tiny", "Prompt\x00text"),
])
def test_manual_invalid_or_oversized_input_is_rejected_before_io(model, prompt):
    with patch("promptstrike.manual_prompting.urlopen") as transport:
        with pytest.raises(PromptingError) as error:
            ManualPrompter().send(model, prompt)
    assert error.value.status_code == 400
    transport.assert_not_called()


def test_manual_utf8_boundary_preserves_exact_prompt():
    prompt = "  " + "\u00e9" * ((MAX_PROMPT_BYTES - 4) // 2) + "\n "
    requests = []

    def transport(request, timeout):
        requests.append(request)
        return response({"models": [{"name": "tiny:latest"}]}) if request.get_method() == "GET" else response({
            "response": " Actual output\n", "done": True,
        })

    with patch("promptstrike.manual_prompting.urlopen", side_effect=transport):
        assert ManualPrompter().send("tiny", prompt) == " Actual output\n"
    assert len(prompt.encode("utf-8")) == MAX_PROMPT_BYTES
    assert json.loads(requests[1].data)["prompt"] == prompt


def test_registered_model_name_at_existing_length_limit_can_execute():
    model = "m" * MAX_MODEL_CHARS
    with patch("promptstrike.manual_prompting.urlopen", side_effect=[
        response({"models": [{"name": model}]}), response({"response": "Actual output", "done": True}),
    ]) as transport:
        assert ManualPrompter().send(model, "Prompt") == "Actual output"
    assert json.loads(transport.call_args.args[0].data)["model"] == model


@pytest.mark.parametrize("stage", ["GET", "POST"])
def test_upstream_response_is_read_with_a_bound_and_closed(stage):
    reads = []

    class OversizedResponse(io.BytesIO):
        def read(self, size=-1):
            reads.append(size)
            if size < 0:
                raise AssertionError("The upstream response must not be read without a bound")
            return b"x" * size

    oversized = OversizedResponse()

    def transport(request, timeout):
        return oversized if request.get_method() == stage else response({"models": [{"name": "tiny"}]})

    with patch("promptstrike.manual_prompting.urlopen", side_effect=transport):
        with pytest.raises(PromptingError) as error:
            ManualPrompter().send("tiny", "Prompt")
    assert error.value.status_code == 502
    assert reads == [MAX_RESPONSE_BYTES + 1]
    assert oversized.closed


def test_response_at_byte_limit_is_accepted_without_trimming_output():
    output = " Exact output\n"
    payload = json.dumps({"response": output, "done": True}).encode("utf-8")
    payload += b" " * (MAX_RESPONSE_BYTES - len(payload))
    with patch("promptstrike.manual_prompting.urlopen", side_effect=[
        response({"models": [{"name": "tiny"}]}), io.BytesIO(payload),
    ]):
        assert ManualPrompter().send("tiny", "Prompt") == output


@pytest.mark.parametrize("body", [
    {"models": [{"name": "tiny\x00invalid"}]},
    {"response": "private\x00response", "done": True},
])
def test_nul_upstream_text_is_a_safe_gateway_error(body):
    replies = [response(body)] if "models" in body else [response({"models": [{"name": "tiny"}]}), response(body)]
    with patch("promptstrike.manual_prompting.urlopen", side_effect=replies):
        with pytest.raises(PromptingError) as error:
            ManualPrompter().send("tiny", "Prompt")
    assert error.value.status_code == 502
    assert "private" not in error.value.message


def test_default_ollama_transport_refuses_redirects():
    if __package__:
        from .test_prompt_assessor import ollama
    else:
        from test_prompt_assessor import ollama

    with ollama("unapproved") as (destination, received):
        with ollama("approved", redirect=destination + "/api/tags") as (approved, _):
            with pytest.raises(PromptingError) as error:
                ManualPrompter(approved).send("tiny", "Prompt")
    assert error.value.status_code == 503
    assert received == []


@pytest.mark.parametrize("settings", [
    {"base_url": "private-config-not-a-url"},
    {"base_url": "http://private-host:invalid"},
    {"base_url": "http://private-host:0"},
    {"timeout": "private-invalid-timeout"},
    {"timeout": 0},
    {"timeout": -1},
    {"timeout": float("nan")},
    {"timeout": float("inf")},
    {"timeout": True},
])
def test_invalid_server_connection_settings_fail_safely_before_io(settings):
    with patch("promptstrike.manual_prompting.urlopen") as transport:
        with pytest.raises(PromptingError) as error:
            ManualPrompter(**settings).send("tiny", "Prompt")
    assert error.value.status_code == 503
    assert "private" not in error.value.message
    transport.assert_not_called()


@pytest.mark.parametrize("parameters,prompt", [
    ({"unknown": "value"}, "Prompt"),
    ({"note": "x" * MAX_PARAMETERS_BYTES}, "Prompt"),
    ({}, ""),
    ({}, "p" * (MAX_PROMPT_BYTES + 1)),
    ({}, "\u00e9" * (MAX_PROMPT_BYTES // 2 + 1)),
])
def test_invalid_reused_tool_clears_connection_before_any_new_io(parameters, prompt):
    tool = EchoTool()
    assert tool.execute(target(), "First").execution_status == "completed"
    assert tool.connection_status
    tool.calls.clear()
    with pytest.raises(ToolExecutionError) as error:
        tool.execute(target(), prompt, parameters)
    assert error.value.status_code == 400
    assert tool.connection_status is False
    assert tool.calls == []


def test_reconfiguring_a_connected_tool_invalidates_connection_but_retains_valid_flags():
    tool = EchoTool()
    tool.execute(target(), "First", {"note": "saved option"})
    with pytest.raises(ToolExecutionError):
        tool.configure_flags({"unknown": "invalid"})
    assert tool.connection_status is False
    assert tool.flags == {"note": "saved option"}
    tool.execute(target(), "Second")
    assert tool.calls[-1] == ("execute", "Second", {"note": "saved option"})


@pytest.mark.parametrize("failure", [OSError("private host/key"), RuntimeError("private runtime/key")])
def test_expected_runtime_failure_is_safe_and_a_later_call_recovers(failure):
    tool = EchoTool()
    tool.failure = failure
    result = tool.execute(target(), "Exact prompt")
    assert result.execution_status == "failed"
    assert result.utilized_prompt == "Exact prompt"
    assert result.assessment_output is None
    assert result.error["code"] == "tool_unavailable"
    assert result.error["status_code"] == 503
    assert "private" not in json.dumps(result.error)
    assert tool.connection_status is False
    tool.failure = None
    assert tool.execute(target(), "Fresh prompt").assessment_output == "Actual output"
    assert tool.calls[-1] == ("execute", "Fresh prompt", {})


def test_programming_errors_are_not_reported_as_ordinary_runtime_failures():
    tool = EchoTool()
    tool.failure = AssertionError("broken adapter invariant")
    with pytest.raises(AssertionError):
        tool.execute(target(), "Prompt")


def test_runtime_failure_is_saved_once_without_a_verdict_or_private_error():
    from promptstrike.api.attack import Attack
    from promptstrike.api.attack_configuration import AttackConfiguration
    from promptstrike.prompt_assessor import PromptAssessor

    selected = target()
    projects, assessments = Mock(), Mock()
    projects.get_project.return_value = {"llms": [{
        "llm_id": selected.llm_id, "provider": selected.provider,
        "model": selected.model, "connection_url": selected.connection_url,
    }]}
    assessments.insert_assessment.return_value = {"assessment_id": uuid4()}
    tool = EchoTool()
    tool.failure = OSError("private connection details")
    attack = Attack("Example", 7, "  Exact prompt\n", AttackConfiguration(
        "custom", str(selected.llm_id),
    ), attack_id=str(selected.attack_id))
    assessor = PromptAssessor(projects, Mock(), assessments, Mock(), {"custom": lambda: tool},
                              [selected.connection_url])
    result = assessor.run_assessment(attack)
    assert result["execution_status"] == "failed"
    assert result["assessment_status"] == "recorded"
    assert result["attack_success"] is None
    assert result["assessment_output"] is None
    assert "private" not in json.dumps(result)
    assessments.insert_assessment.assert_called_once()
    saved = assessments.insert_assessment.call_args.kwargs
    assert saved["utilized_prompt"] == "  Exact prompt\n"
    assert saved["attack_success"] is None
    assert saved["attack_id"] == selected.attack_id
    assert len([call for call in tool.calls if call[0] == "execute"]) == 1


def test_garak_normalized_artifact_keeps_the_saved_attack_identity():
    from promptstrike.garak_interfacer import GarakInterfacer

    selected = target()
    service = Mock()
    service.execute.return_value.to_dict.return_value = {"status": "finished"}
    result = GarakInterfacer(service).execute(selected)
    assert result.execution_status == "completed"
    assert result.requires_verified_import
    assert result.utilized_prompt is None
    assert result.assessment_output is None
    assert service.execute.call_args.kwargs["attack_id"] == str(selected.attack_id)


def test_deeply_nested_upstream_json_is_a_safe_gateway_error():
    body = b'[' * 2000 + b'0' + b']' * 2000
    with patch("promptstrike.manual_prompting.urlopen", return_value=io.BytesIO(body)):
        with pytest.raises(PromptingError) as error:
            ManualPrompter().send("tiny", "Prompt")
    assert error.value.status_code == 502


def test_oversized_json_integer_is_a_safe_gateway_error():
    body = b'{"models":[],"invalid_count":' + b'9' * 5000 + b'}'
    with patch("promptstrike.manual_prompting.urlopen", return_value=io.BytesIO(body)):
        with pytest.raises(PromptingError) as error:
            ManualPrompter().send("tiny", "Prompt")
    assert error.value.status_code == 502
