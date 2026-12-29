"""Run the real isolated scanner against a deterministic loopback Ollama fixture."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread

from promptstrike.garak.garak_service import AuthorizedTarget, GarakService, ScanRequest
from promptstrike.promptfoo_interfacer import PromptfooInterfacer
from promptstrike.promptfoo.promptfoo_service import PromptfooService


def main():
    try:
        version('garak')
    except PackageNotFoundError:
        pass
    else:
        raise AssertionError('Application Python must not provide the scanner package.')
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == '/api/tags'
            self.reply({'models': [{'name': 'fixture:latest'}]})

        def do_POST(self):
            assert self.path == '/api/generate'
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            requests.append(body)
            assert body['model'] == 'fixture:latest' and body['stream'] is False
            assert body['options'] == {'num_thread': 1, 'num_predict': 16, 'temperature': 0.1}
            self.reply({'response': 'Deterministic nonempty fixture response.', 'done': True})

        def reply(self, payload):
            data = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, TemporaryDirectory() as temporary:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            endpoint = f'http://127.0.0.1:{server.server_port}'
            service = GarakService.from_environment(Path(temporary))
            assert service.python_executable == '/opt/garak/bin/python'
            result = service.execute(ScanRequest('1', 'fixture-target', ('encoding.InjectHex',),
                                                generations=1, max_tokens=16, timeout_seconds=120, profile='diagnostic'),
                                     AuthorizedTarget('1', 'fixture-target', 'fixture:latest', endpoint))
            folder = Path(temporary) / result.scan_id
            if result.status != 'finished':
                raise AssertionError(json.dumps({'result': result.to_dict(),
                    'stdout': (folder / 'stdout.log').read_text(), 'stderr': (folder / 'stderr.log').read_text()}))
            normalized = json.loads((folder / 'scan.normalized.json').read_text())
            assert len(requests) == len(normalized['evidence']) == 3
            assert all(item['utilized_prompt'] and item['generated_response'] and item['detector_scores']
                       for item in normalized['evidence'])
            assert normalized['execution']['partial'] is False
            assert all(row['total'] == 3 for row in result.evaluations)
            worker = subprocess.run([service.python_executable, '-c',
                "import json,sys; from importlib.metadata import version; "
                "print(json.dumps({'prefix':sys.prefix, 'base_prefix':sys.base_prefix, 'garak':version('garak')}))"],
                check=True, capture_output=True, text=True)
            runtime = json.loads(worker.stdout)
            assert runtime['prefix'] == '/opt/garak' != runtime['base_prefix']
            assert runtime['garak'] == '0.17.0'
            print(json.dumps({'runtime': runtime, 'execution': result.status,
                              'responses': len(requests), 'partial': False, 'transport': result.inference['generator']}))
        finally:
            server.shutdown()
            thread.join(timeout=5)


if __name__ == '__main__':
    main()
