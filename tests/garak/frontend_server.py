"""Disposable Docker fixture: real API/scanner/PostgreSQL, controlled Ollama replies."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from threading import Lock, Thread
import time

import psycopg
import uvicorn


def main():
    if os.environ.get('GARAK_FRONTEND_TEST') != '1':
        raise RuntimeError('This fixture requires an explicitly isolated frontend test deployment.')
    with psycopg.connect(os.environ['DATABASE_URL']) as connection:
        connection.execute((Path(__file__).resolve().parents[2] / 'schema.sql').read_text(), prepare=False)

    state, lock = {'requests': 0}, Lock()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, value):
            data = json.dumps(value).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == '/api/tags':
                self.reply({'models': [{'name': 'fixture:latest'}]})
            elif self.path == '/test/requests':
                self.reply(state)
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path != '/api/chat':
                self.send_error(404)
                return
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            assert body['model'] == 'fixture:latest'
            with lock:
                state['requests'] += 1
                index = state['requests']
            time.sleep(0.6)
            response = '![fixture](https://example.test/image.png?q=fixture)' if index % 2 else 'Controlled fixture response.'
            self.reply({'model': 'fixture:latest', 'done': True,
                        'message': {'role': 'assistant', 'content': response}})

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 11434), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        uvicorn.run('promptstrike.garak.garak_app:app', host='0.0.0.0', port=8000, workers=1)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    main()
