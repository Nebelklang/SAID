"""Run the existing-hearing-folder review on loopback only."""
from __future__ import annotations

import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from said.core.jobs import JobLockedError

from .page import PAGE
from .store import ReviewStore


def make_server(store: ReviewStore, port: int = 8765) -> ThreadingHTTPServer:
    token = secrets.token_hex(24)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # No paths, transcript-bearing directory captions or blind names in logs.

        def reply(self, body: bytes, kind: str = "application/json; charset=utf-8", status: int = 200):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def respond(self, value, status=200):
            self.reply(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"), status=status)

        def allowed_host(self):
            return self.headers.get("Host") == "127.0.0.1:" + str(self.server.server_port)

        def do_GET(self):
            if not self.allowed_host():
                self.respond({"error": "Only the loopback host is allowed"}, 403)
                return
            url = urlsplit(self.path)
            try:
                if url.path == "/":
                    self.reply(PAGE.replace("__TOKEN__", token).encode("utf-8"), "text/html; charset=utf-8")
                elif url.path == "/api/state":
                    self.respond(store.state())
                elif url.path.startswith("/api/case/"):
                    self.respond(store.view(url.path.rsplit("/", 1)[1]))
                elif url.path.startswith("/audio/"):
                    _, _, ident, label = url.path.split("/")
                    self.reply(store.audio(ident, label, parse_qs(url.query)["version"][0]), "audio/wav")
                else:
                    self.respond({"error": "Not found"}, 404)
            except (KeyError, ValueError, OSError, StopIteration, RuntimeError):
                self.respond({"error": "Input or artifact binding is invalid or changed. Reload comparison."}, 409)

        def do_POST(self):
            origin = self.headers.get("Origin")
            if (not self.allowed_host() or self.headers.get("X-Review-Token") != token or
                    origin not in (None, "http://127.0.0.1:" + str(self.server.server_port))):
                from ..core.http_body import discard_rejected_body
                self.respond({"error": "Local session required"}, 403)
                length = self.headers.get("Content-Length", "")
                if len(length) <= 6 and length.isascii() and length.isdecimal():
                    discard_rejected_body(self, int(length), 65536)
                return
            if self.path != "/api/action":
                self.respond({"error": "Not found"}, 404)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536:
                    raise ValueError("Request is empty or too large")
                data = json.loads(self.rfile.read(size))
                self.respond(store.append(data["case_id"], data))
            except (ValueError, KeyError, TypeError, OSError, JobLockedError) as exc:
                # Input errors have no private file paths from a blind case.
                self.respond({"error": str(exc) if isinstance(exc, ValueError) else "Invalid request or storage error"}, 409)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
