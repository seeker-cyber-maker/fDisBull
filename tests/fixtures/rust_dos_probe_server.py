"""Local stand-in for the Rust-DOS debug server used in probe lifecycle tests."""
import json
import os
import signal
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body, **headers):
        self.send_response(code)
        self.send_header('Content-Length', str(len(body)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != '/api/status':
            Path('redirect-followed').touch()
            self.reply(200, b'{"paused":false}')
        elif mode == 'redirect':
            self.reply(302, b'', Location='/redirect-target')
        elif mode == 'slow-headers':
            try:
                for byte in b'HTTP/1.0 200 OK\r\nContent-Length: 16\r\n\r\n{"paused":false}':
                    self.wfile.write(bytes([byte]))
                    time.sleep(0.04)
            except OSError:
                pass
        else:
            self.reply(200, b'{"paused":false}')

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/api/control/fast_forward':
            assert body in ({'on': True}, {'on': False})
            self.reply(200, json.dumps({'requested': body['on']}).encode())
            return
        assert self.path == '/api/control/quit'
        assert body == {}
        if mode == 'error':
            self.reply(500, b'quit unavailable')
        elif mode == 'bad-ack':
            self.reply(200, b'{"shutting_down":false}')
        else:
            self.reply(200, b'{"ok":true,"shutting_down":true}')
        if mode != 'hang':
            self.server.shutdown()


if __name__ == '__main__':
    mode = sys.argv[1]
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        print(f'Debug server listening on http://127.0.0.1:{server.server_port}/', flush=True)
        server.serve_forever(poll_interval=0.01)
    if mode == 'signal':
        os.kill(os.getpid(), signal.SIGTERM)
    sys.exit(23 if mode == 'crash' else 0)
