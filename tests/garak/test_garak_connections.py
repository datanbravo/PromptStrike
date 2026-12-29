"""Registered destinations select protocols by API responses, not provider labels."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from unittest.mock import Mock
from uuid import uuid4

import pytest

from promptstrike.garak.garak_bridge import GarakBridge
from promptstrike.garak.garak_connections import ConnectionError, discover, normalize_url, validate_key
from promptstrike.garak.garak_service import GarakError


@pytest.fixture
def model_api():
    state = {'calls': [], 'protocol': 'ollama', 'models': ['one:latest', 'two:latest'], 'key': None,
             'redirect': False, 'inference': []}
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state['calls'].append((self.path, self.headers.get('Authorization')))
            if state['redirect']:
                self.send_response(302)
                self.send_header('Location', '/should-not-be-called')
                self.end_headers()
                return
            if state['key'] and self.headers.get('Authorization') != 'Bearer ' + state['key']:
                self.send_response(401)
                self.end_headers()
                return
            native = self.path == '/api/tags' and state['protocol'] == 'ollama'
            if not native and self.path != '/openai/v1/models' and self.path != '/v1/models':
                self.send_response(404)
                self.end_headers()
                return
            data = {'models': [{'name': name} for name in state['models']]} if native else {
                'data': [{'id': name} for name in state['models']]}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            state['inference'].append((self.path, payload))
            if state['key']:
                assert self.headers.get('Authorization') == 'Bearer ' + state['key']
            if self.path.endswith('/chat/completions'):
                body = {'choices': [{'message': {'content': 'Saved compatible response'}}]}
            else:
                body = {'response': 'Saved native response', 'done': True}
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def log_message(self, *args):
            pass
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', state
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_native_discovery_allows_multiple_models(model_api):
    base, state = model_api
    info = discover(base)
    assert info.protocol == 'ollama' and info.base_url == base
    assert info.select_model('one') == 'one:latest'
    assert info.select_model('two:latest') == 'two:latest'
    assert state['calls'] == [('/api/tags', None)]


@pytest.mark.parametrize('path', ['', '/openai/v1', '/openai/v1/chat/completions'])
def test_compatible_api_discovery_uses_exact_ids_and_temporary_key(model_api, path):
    base, state = model_api
    state.update(protocol='openai_chat', models=['openai/gpt-oss-20b'], key='temporary-key')
    info = discover(base + path, 'temporary-key')
    assert info.protocol == 'openai_chat'
    assert info.select_model('openai/gpt-oss-20b') == 'openai/gpt-oss-20b'
    with pytest.raises(ConnectionError, match='not listed'):
        info.select_model('openai/gpt-oss-20b:latest')
    assert all(auth == 'Bearer temporary-key' for _, auth in state['calls'])


def test_failed_auth_and_redirect_do_not_launch_or_follow(model_api):
    base, state = model_api
    state['key'] = 'key'
    with pytest.raises(ConnectionError) as error:
        discover(base + '/openai/v1')
    assert error.value.code == 'target_authentication'
    state.update(key=None, redirect=True, calls=[])
    with pytest.raises(ConnectionError):
        discover(base)
    assert state['calls'] == [('/api/tags', None)]


@pytest.mark.parametrize('url', ['file:///etc/passwd', 'http://user:pass@host', 'http://host?key=secret',
    'http://host/#fragment', 'http://host:99999', 'http://host/../admin', 'http://host/white space',
    'http://bad"host', 'http://host\\path'])
def test_invalid_urls_are_rejected(url):
    with pytest.raises(ConnectionError):
        normalize_url(url)


@pytest.mark.parametrize('key', ['', 'line\nbreak', 'a b', 'quoted"key', 'escaped\\key', 'a' * 4097])
def test_invalid_key_never_becomes_an_http_header(key):
    with pytest.raises(ConnectionError):
        validate_key(key, 'https://example.test/v1')


def test_remote_plaintext_key_rejected_but_keyless_windows_ollama_allowed():
    validate_key(None, 'http://10.0.2.2:11434')
    with pytest.raises(ConnectionError):
        validate_key('private-key', 'http://10.0.2.2:11434')


@pytest.mark.parametrize('provider', ['Local / Ollama', 'Other approved provider', 'new provider name'])
def test_registered_windows_target_is_allowed_without_static_list(provider):
    projects, scans, target_id = Mock(), Mock(), uuid4()
    projects.get_project.return_value = {'llms': [{'llm_id': target_id, 'provider': provider,
        'model': 'qwen3:8b', 'connection_url': 'http://10.0.2.2:11434', 'connection_status': 'connected'}]}
    bridge = GarakBridge(projects, scans, ['http://127.0.0.1:11434'])
    resolved = bridge.resolve_target(7, target_id)
    assert resolved.base_url == 'http://10.0.2.2:11434' and resolved.model == 'qwen3:8b'
    projects.get_project.assert_called_once_with(7)
    projects.get_project.return_value['llms'][0]['connection_status'] = 'unknown'
    with pytest.raises(GarakError) as error:
        bridge.resolve_target(7, target_id)
    assert error.value.code == 'connection_not_tested'
