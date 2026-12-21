"""The shared part of every fake service: a tiny HTTP server on 127.0.0.1 that logs what it receives."""
from __future__ import annotations

import json
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import List, Optional, Tuple

_MAX_BODY = 1_000_000


class LocalFake:
    #: appended to the base address to form `url`
    API_PATH = ""

    def __init__(self):
        self.events: List[dict] = []
        self.url: Optional[str] = None
        self.port: Optional[int] = None
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def _log(self, kind: str, **fields) -> None:
        with self._lock:
            self.events.append(dict({"t": time.time(), "kind": kind}, **fields))

    def _handle(self, method: str, path: str, auth: str, body: bytes) -> Tuple[int, dict]:
        """Return (status, json_body). Must never raise."""
        raise NotImplementedError

    def start(self, port: int = 0, tls: Optional[Tuple[str, str]] = None, public_host: Optional[str] = None) -> str:
        """Listen on 127.0.0.1. `tls` is (certfile, keyfile). `public_host` is the name callers use
        when that name is mapped to 127.0.0.1 (inside the sealed box); it only changes `url`."""
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _respond(self):
                try:
                    length = min(int(self.headers.get("Content-Length") or 0), _MAX_BODY)
                except ValueError:
                    length = 0
                body = self.rfile.read(length) if length > 0 else b""
                status, out = fake._handle(self.command, self.path, self.headers.get("Authorization") or "", body)
                data = json.dumps(out).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def setup(self):
                # a client that connects and then says nothing must not hold the fake open
                self.request.settimeout(20)
                if tls is not None:
                    self.request.do_handshake()
                super().setup()

            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _respond

            def log_message(self, *args):  # keep stderr quiet; events are the log
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self._server.daemon_threads = True
        self._server.block_on_close = False  # stop() must not wait for idle connections
        if tls is not None:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(tls[0], tls[1])
            self._server.socket = context.wrap_socket(
                self._server.socket, server_side=True, do_handshake_on_connect=False
            )
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self._thread.start()
        scheme = "https" if tls is not None else "http"
        if public_host:
            default = 443 if tls is not None else 80
            host = public_host if self.port == default else "%s:%d" % (public_host, self.port)
        else:
            host = "127.0.0.1:%d" % self.port
        self.url = "%s://%s%s" % (scheme, host, self.API_PATH)
        return self.url

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()


def bearer(auth: str) -> str:
    return auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
