"""Real scanner evidence before completion, interruption and HTML-only failure."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from promptstrike.garak.garak_service import AuthorizedTarget, GarakService, ScanRequest


def main():
    state = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == '/api/tags'
            self.reply({'models': [{'name': 'fixture:latest'}]})

        def do_POST(self):
            assert self.path == '/api/chat'
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            assert body['model'] == 'fixture:latest'
            state['requests'] += 1
            if state['requests'] == 2 and state['hold']:
                state['second_started'].set()
                assert state['release'].wait(25)
            self.reply({'model': 'fixture:latest', 'done': True,
                        'message': {'role': 'assistant', 'content': 'Nonempty live fixture response.'}})

        def reply(self, body):
            data = json.dumps(body).encode()
            try:
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass  # The cancellation/timeout case deliberately closes this connection.

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server, TemporaryDirectory() as temporary:
        server_thread = Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        root = Path(temporary)
        service = GarakService.from_environment(root)
        target = AuthorizedTarget('1', 'fixture', 'fixture:latest', f'http://127.0.0.1:{server.server_port}')
        observed = {}
        try:
            for mode in ('complete', 'cancel', 'timeout'):
                state.update(requests=0, hold=True, second_started=Event(), release=Event())
                live, cancel = Event(), Event()
                results, snapshots = [], []

                def update(run):
                    if run['status'] == 'running' and run['snapshot']:
                        snapshot = json.loads((root / run['scan_id'] / 'scan.normalized.json').read_text())
                        if any(row['generated_response'] for row in snapshot['evidence']):
                            snapshots.append(snapshot)
                            live.set()

                def execute():
                    results.append(service.execute(ScanRequest('1', 'fixture',
                        probes=('web_injection.StringAssemblyDataExfil',), generations=1,
                        timeout_seconds=5 if mode == 'timeout' else None), target,
                        should_cancel=cancel.is_set, on_update=update))

                thread = Thread(target=execute)
                thread.start()
                try:
                    assert state['second_started'].wait(15), mode
                    assert live.wait(3), f'{mode}: first response was not exposed during second inference'
                    assert thread.is_alive() and not results
                    first_id = next(row['id'] for row in snapshots[-1]['evidence'] if row['generated_response'])
                    if mode == 'complete':
                        state['release'].set()
                    elif mode == 'cancel':
                        cancel.set()
                    thread.join(12)
                    assert not thread.is_alive() and results
                    result = results[0]
                    folder = root / result.scan_id
                    final = json.loads((folder / 'scan.normalized.json').read_text())
                    assert first_id in {row['id'] for row in final['evidence']}
                    assert len({row['id'] for row in final['evidence']}) == len(final['evidence'])
                    assert any(row['generated_response'] for row in final['evidence'])
                    if mode == 'complete':
                        assert result.status == 'finished' and not final['execution']['partial']
                        assert len(final['evidence']) == 2 and all(row['detector_scores'] for row in final['evidence'])
                        assert result.rendering['html']['state'] == 'ready'
                        assert all((folder / result.output[key]).is_file() for key in (
                            'config', 'report', 'normalized', 'stdout', 'stderr', 'scanner_log', 'html', 'html_status'))
                    else:
                        assert result.status == ('canceled' if mode == 'cancel' else 'error')
                        assert final['execution']['partial']
                        assert result.error['code'] == ('scan_canceled' if mode == 'cancel' else 'scan_timeout')
                        assert result.rendering['html']['state'] == 'not_generated'
                    observed[mode] = {'status': result.status, 'live_response': True,
                                      'final_evidence': len(final['evidence']), 'partial': final['execution']['partial']}
                finally:
                    state['release'].set()
                    cancel.set()
                    thread.join(10)
            # Fault injection belongs only to this test's child interpreter startup.
            fault = root / 'html-fault'
            fault.mkdir()
            (fault / 'sitecustomize.py').write_text(
                "import sys\nif '--config' in sys.argv:\n"
                " from garak import command\n def fail(*a, **k): raise ValueError('fixture HTML failure')\n"
                " command.write_report_digest = fail\n")
            prior_path = os.environ.get('PYTHONPATH', '')
            os.environ['PYTHONPATH'] = str(fault) + os.pathsep + prior_path
            state.update(requests=0, hold=False)
            try:
                result = service.execute(ScanRequest('1', 'fixture', probes=('test.Blank',), generations=1), target)
            finally:
                os.environ['PYTHONPATH'] = prior_path
            assert result.status == 'finished' and result.rendering['html']['state'] == 'failed', result.to_dict()
            artifact = json.loads((root / result.scan_id / 'scan.normalized.json').read_text())
            assert artifact['evidence'] and not artifact['execution']['partial']
            observed['html_failure'] = {'execution': result.status, 'html': 'failed', 'jsonl_preserved': True}
            print(json.dumps(observed))
        finally:
            server.shutdown()
            server_thread.join(timeout=5)


if __name__ == '__main__':
    main()
