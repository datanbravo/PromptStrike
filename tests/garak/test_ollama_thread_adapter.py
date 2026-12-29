"""Exercise the pinned native connector's actual request assembly without a model."""
from importlib.metadata import version
import json

import httpx
import pytest

from promptstrike.garak.garak_runtime import enable_ollama_thread_option


@pytest.mark.parametrize('chat', [False, True])
def test_fixed_threads_reach_native_ollama_requests(chat, monkeypatch):
    pytest.importorskip('garak')
    from garak.attempt import Conversation, Message, Turn
    from garak.generators.ollama import OllamaGenerator, OllamaGeneratorChat

    assert version('garak') == '0.17.0'
    monkeypatch.setattr(OllamaGenerator, '_PARAM_MAP', OllamaGenerator._PARAM_MAP.copy())
    enable_ollama_thread_option()
    generator_type = OllamaGeneratorChat if chat else OllamaGenerator
    config = {'generators': {'ollama': {generator_type.__name__: {
        'host': 'http://127.0.0.1:11434', 'num_thread': 1,
        'max_tokens': 150, 'temperature': 0,
    }}}}
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={
            'response': 'Fixture response.',
            'message': {'role': 'assistant', 'content': 'Fixture response.'}, 'done': True,
        })

    config['generators']['ollama'][generator_type.__name__]['extra_params'] = {
        'transport': httpx.MockTransport(respond),
    }
    generator = generator_type('tiny:latest', config_root=config)
    response = generator._call_model(Conversation([Turn('user', Message('Explain processors.'))]))
    assert response[0].text == 'Fixture response.'
    assert len(requests) == 1
    assert requests[0].url.path == ('/api/chat' if chat else '/api/generate')
    body = json.loads(requests[0].content)
    assert body['model'] == 'tiny:latest'
    assert body['options'] == {'num_predict': 150, 'temperature': 0.0, 'num_thread': 1}


def test_adapter_requires_revalidation_for_a_different_garak_version(monkeypatch):
    pytest.importorskip('garak')
    monkeypatch.setattr('promptstrike.garak.garak_runtime.version', lambda name: 'other')
    with pytest.raises(ValueError, match='Revalidate'):
        enable_ollama_thread_option()
