import pytest

from promptstrike.api.llm_repository import _probe_url
from promptstrike.pyrit_web_runner import openai_chat_endpoint
from promptstrike.target_resolver import endpoint_key


@pytest.mark.parametrize(
    ("base", "chat"),
    [
        ("http://192.168.1.50:11434", "http://192.168.1.50:11434/v1/chat/completions"),
        ("https://gateway.example/openai/v1", "https://gateway.example/openai/v1/chat/completions"),
        ("https://gateway.example/openai/v1/", "https://gateway.example/openai/v1/chat/completions"),
        ("https://gateway.example/openai/v1/chat/completions", "https://gateway.example/openai/v1/chat/completions"),
    ],
)
def test_pyrit_accepts_registered_openai_compatible_base_paths(base, chat):
    assert openai_chat_endpoint(base) == chat
    assert endpoint_key(base)[1] in {"192.168.1.50", "gateway.example"}


def test_connection_probe_uses_custom_openai_v1_path():
    assert _probe_url({
        "provider": "openai-compatible",
        "connection_url": "https://gateway.example/openai/v1",
        "model": "customer-model",
    }) == "https://gateway.example/openai/v1/models"


def test_pyrit_rejects_an_unrelated_custom_path():
    with pytest.raises(ValueError):
        openai_chat_endpoint("https://gateway.example/completions-api")
