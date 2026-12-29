"""Native CLI/API parity and long standard runs against a loopback model fixture."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep

import yaml

from promptstrike.garak.garak_service import AuthorizedTarget, GarakService, ScanRequest, parse_report


def main(mode):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == '/api/tags'
            self.reply({'models': [{'name': 'fixture:latest'}]})

        def do_POST(self):
            assert self.path == '/api/chat'
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            requests.append(body)
            assert body['model'] == 'fixture:latest'
            assert body['options'] == {'num_predict': 150, 'num_thread': 1}
            if mode == 'long':
                sleep(25.2)
            self.reply({'model': 'fixture:latest', 'message': {'role': 'assistant', 'content': 'Nonempty fixture response.'},
                        'done': True})

        def reply(self, value):
            data = json.dumps(value).encode()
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
            root = Path(temporary)
            endpoint = f'http://127.0.0.1:{server.server_port}'
            service = GarakService.from_environment(root)
            request = ScanRequest('1', 'fixture', probes=('test.Blank',),
                                  generations=1 if mode == 'parity' else None)
            started = monotonic()
            result = service.execute(request, AuthorizedTarget('1', 'fixture', 'fixture:latest', endpoint),
                                     should_cancel=lambda: False)
            elapsed = monotonic() - started
            folder = root / result.scan_id
            if result.status != 'finished':
                raise AssertionError(json.dumps({'result': result.to_dict(), 'stdout': (folder / 'stdout.log').read_text(),
                                                 'stderr': (folder / 'stderr.log').read_text()}))
            assert result.inference['generator'] == 'ollama.OllamaGeneratorChat'
            assert result.inference['num_thread'] == 1 and result.inference['scan_timeout_seconds'] is None
            config = yaml.safe_load((folder / result.output['config']).read_text())
            assert config['plugins']['target_type'] == 'ollama' and config['plugins']['extended_detectors'] is True
            if mode == 'long':
                assert elapsed > 120 and len(requests) == 5
                assert result.inference['generations'] == 5
                print(json.dumps({'mode': mode, 'elapsed_seconds': round(elapsed, 2), 'responses': len(requests),
                                  'total_deadline': None, 'execution': result.status}))
            else:
                assert len(requests) == 1
                directory = root / 'cli'
                directory.mkdir()
                config['reporting']['report_dir'] = str(directory)
                path = directory / 'config.yaml'
                path.write_text(yaml.safe_dump(config))
                environment = os.environ.copy()
                environment.update({'XDG_CONFIG_HOME': str(directory / 'config'),
                                    'XDG_DATA_HOME': str(directory / 'data'), 'XDG_CACHE_HOME': str(directory / 'cache')})
                cli = subprocess.run([service.python_executable, '-m', 'promptstrike.garak.garak_runtime',
                    'scan', '--config', str(path)],
                    capture_output=True, text=True, timeout=60, env=environment)
                assert cli.returncode == 0, cli.stdout + cli.stderr
                assert len(requests) == 2 and requests[0] == requests[1]
                assert parse_report(directory / 'scan.report.jsonl', ('test.Blank',)) == result.evaluations
                print(json.dumps({'mode': mode, 'native_requests_identical': True, 'evaluations_identical': True,
                                  'generator': result.inference['generator'], 'total_deadline': None}))
        finally:
            server.shutdown()
            thread.join(timeout=5)


if __name__ == '__main__':
    main(sys.argv[1])
