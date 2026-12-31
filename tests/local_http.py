"""Ephemeral loopback server for exercising real HTTP without models or external I/O."""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer


class LoopbackServer(ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer.server_bind looks up an FQDN even for a numeric bind.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self):
        self.server.handle_request_data(self, None)

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        self.server.handle_request_data(self, json.loads(self.rfile.read(length)))

    def respond(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

    def event(self, **delta):
        body = json.dumps({"choices": [{"delta": delta}]}, ensure_ascii=False)
        self.wfile.write(f"data: {body}\n\n".encode())
        self.wfile.flush()


@contextmanager
def server(handle):
    with LoopbackServer(("127.0.0.1", 0), Handler) as httpd:
        httpd.handle_request_data = handle
        thread = threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield httpd.server_port
        finally:
            httpd.shutdown()
            thread.join()
