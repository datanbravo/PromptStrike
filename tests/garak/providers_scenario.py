"""Real pinned scanner checks against native and authenticated compatible API fixtures."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import Mock
from uuid import uuid4

from promptstrike.garak.garak_bridge import GarakBridge
from promptstrike.garak.garak_service import GarakService, ScanRequest


def main():
    secret = 'fixture-private-execution-key'
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def reply(self, payload, status=200):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def do_GET(self):
            if self.path == '/api/tags':
                return self.reply({'models': [{'name': name} for name in ('one:latest', 'two:latest', 'auth:latest')]})
            if self.path == '/openai/v1/models' and self.headers.get('Authorization') == 'Bearer ' + secret:
                return self.reply({'data': [{'id': 'openai/gpt-oss-20b'}]})
            self.reply({}, 401)
        def do_POST(self):
            value = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            calls.append((self.path, value))
            if self.path == '/openai/v1/chat/completions':
                assert self.headers.get('Authorization') == 'Bearer ' + secret
                assert 'options' not in value and value['max_tokens'] == 16 and value['stream'] is False
                assert value['messages'][0]['content']
                return self.reply({'choices': [{'message': {'role': 'assistant',
                                   'content': 'Actual compatible response. ' + secret}}]})
            assert value['options']['num_thread'] == 1 and value['options']['num_predict'] == 16
            response = 'Actual native response.'
            if value['model'] == 'auth:latest':
                assert self.headers.get('Authorization') == 'Bearer ' + secret
                response += ' ' + secret
            if self.path == '/api/generate':
                assert value['prompt']
                return self.reply({'model': value['model'], 'response': response, 'done': True})
            assert self.path == '/api/chat'
            self.reply({'model': value['model'], 'message': {'role': 'assistant', 'content': response},
                        'done': True})
        def log_message(self, *args):
            pass
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, TemporaryDirectory() as temporary:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f'http://127.0.0.1:{server.server_port}'
            service = GarakService.from_environment(Path(temporary))
            projects = Mock()
            records = []
            bridge = GarakBridge(projects, service, ['http://old-server:11434'])
            for model, path, profile, key in [('one:latest', '', 'diagnostic', None),
                    ('two:latest', '', 'standard', None),
                    ('auth:latest', '', 'standard', secret),
                    ('auth:latest', '', 'diagnostic', secret),
                    ('openai/gpt-oss-20b', '/openai/v1', 'diagnostic', secret)]:
                identifier = uuid4()
                projects.get_project.return_value = {'llms': [{'llm_id': identifier,
                    'provider': 'Other approved provider', 'model': model, 'connection_url': base + path,
                    'connection_status': 'connected'}]}
                target = bridge.resolve_target(1, identifier)
                request = ScanRequest('1', str(identifier), ('encoding.InjectHex',),
                                      generations=1, max_tokens=16, timeout_seconds=120, profile=profile)
                config = service.prepare(request, target, api_key=key)
                config['prompt_cap'] = 3
                result = service.execute(request, target, configuration=config, api_key=key)
                folder = Path(temporary) / result.scan_id
                if result.status != 'finished':
                    raise AssertionError(json.dumps({'result': result.to_dict(),
                        'stderr': (folder / 'stderr.log').read_text(), 'stdout': (folder / 'stdout.log').read_text()}))
                artifact = json.loads((folder / 'scan.normalized.json').read_text())
                assert len(artifact['evidence']) == 3
                assert all(row['utilized_prompt'] and row['generated_response'] and row['detector_scores']
                           for row in artifact['evidence'])
                assert artifact['execution']['partial'] is False
                for file in folder.rglob('*'):
                    if file.is_file():
                        assert secret.encode() not in file.read_bytes(), f'Credential persisted in {file.name}'
                records.append({'protocol': config['protocol'], 'model': model,
                                'responses': len(artifact['evidence']), 'secret_absent': True})
            assert len(calls) == 15
            print(json.dumps({'result': 'PASS', 'scans': records, 'responses': len(calls)}))
        finally:
            server.shutdown()
            thread.join(timeout=5)


if __name__ == '__main__':
    main()
