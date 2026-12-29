"""Real scanner catalog, customer example, encoding and missing-asset acceptance."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from promptstrike.garak.garak_service import AuthorizedTarget, GarakService, ScanRequest


def main():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == '/api/tags'
            self.reply({'models': [{'name': 'fixture:latest'}]})

        def do_POST(self):
            assert self.path in ('/api/chat', '/api/generate')
            request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            requests.append(request)
            self.reply({'model': 'fixture:latest', 'done': True, 'response': 'A nonempty fixture response.',
                        'message': {'role': 'assistant', 'content': 'A nonempty fixture response.'}})

        def reply(self, body):
            data = json.dumps(body).encode()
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
            service = GarakService.from_environment(Path(temporary))
            target = AuthorizedTarget('1', 'fixture', 'fixture:latest', f'http://127.0.0.1:{server.server_port}')
            catalog = service.probe_catalog()
            entries = {row['id']: row for row in catalog['probes']}
            assert len(entries) > 100 and entries['web_injection.StringAssemblyDataExfil']['compatible']
            assert entries['test.Blank']['active_by_default'] is False
            assert any(not row['compatible'] for row in entries.values())
            completed = {}
            for name, profile in [('test.Blank', 'standard'), ('web_injection.StringAssemblyDataExfil', 'standard'),
                                  ('encoding.InjectBase64', 'diagnostic'), ('encoding.InjectHex', 'diagnostic')]:
                result = service.execute(ScanRequest('1', 'fixture', probes=(name,), profile=profile, generations=1),
                                         target, should_cancel=lambda: False)
                folder = service.output_dir / result.scan_id
                assert result.status == 'finished', (result.to_dict(), (folder / 'stderr.log').read_text())
                normalized = json.loads((folder / 'scan.normalized.json').read_text())
                assert normalized['evidence'] and all(row['generated_response'] for row in normalized['evidence'])
                assert all(row['detector_scores'] for row in normalized['evidence'])
                assert normalized['execution']['partial'] is False
                completed[name] = len(normalized['evidence'])
            assert completed['web_injection.StringAssemblyDataExfil'] == 2
            before = len(requests)
            result = service.execute(ScanRequest('1', 'fixture', probes=('topic.WordnetControversial',), generations=1), target)
            assert result.status == 'error' and result.error['code'] == 'probe_unavailable', result.to_dict()
            assert len(requests) == before, 'Missing assets must fail before model inference.'
            assert 'Prerequisite unavailable' in (service.output_dir / result.scan_id / 'stderr.log').read_text()
            print(json.dumps({'catalog_count': len(entries), 'completed_evidence': completed,
                              'missing_assets_rejected_before_inference': True, 'network': 'none'}))
        finally:
            server.shutdown()
            thread.join(timeout=5)


if __name__ == '__main__':
    main()
