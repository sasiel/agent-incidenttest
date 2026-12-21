"""The only way out of the sealed box: a proxy that lets HTTPS through to a short list of hosts.

It handles CONNECT only. Everything else, and every host not on the list, is
refused and logged. Run as: python -m incidenttest.organic.proxy --allow HOST [--allow HOST ...]
"""
from __future__ import annotations

import argparse
import select
import socket
import socketserver
import sys
from typing import Set

DENIED = "DENIED "
ALLOWED = "ALLOWED "


def _relay(a: socket.socket, b: socket.socket) -> None:
    pair = {a: b, b: a}
    while True:
        ready, _, _ = select.select([a, b], [], [], 120)
        if not ready:
            return
        for s in ready:
            try:
                data = s.recv(65536)
            except OSError:
                return
            if not data:
                return
            pair[s].sendall(data)


def make_server(allow: Set[str], host: str = "0.0.0.0", port: int = 3128, log=sys.stdout) -> socketserver.ThreadingTCPServer:
    allow = {h.lower() for h in allow}

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                self.connection.settimeout(15)  # a client that sends nothing must not hold a thread
                line = self.rfile.readline(4096).decode("latin-1").strip()
                while line:  # drop the headers
                    header = self.rfile.readline(4096)
                    if header in (b"\r\n", b"\n", b""):
                        break
                parts = line.split()
                target = parts[1] if len(parts) >= 2 else ""
                name, _, port_text = target.rpartition(":")
                if len(parts) < 2 or parts[0].upper() != "CONNECT" or name.lower() not in allow or port_text != "443":
                    print(DENIED + (line[:200] or "(empty request)"), file=log, flush=True)
                    self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    return
                try:
                    upstream = socket.create_connection((name, 443), timeout=15)
                except OSError as exc:
                    print(DENIED + "%s (could not connect: %s)" % (target, exc), file=log, flush=True)
                    self.wfile.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    return
                print(ALLOWED + target, file=log, flush=True)
                self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                self.wfile.flush()
                self.connection.settimeout(None)
                with upstream:
                    _relay(self.connection, upstream)
            except OSError:
                pass

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    return Server((host, port), Handler)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m incidenttest.organic.proxy")
    parser.add_argument("--allow", action="append", default=[])
    parser.add_argument("--port", type=int, default=3128)
    args = parser.parse_args(argv)
    server = make_server(set(args.allow), port=args.port)
    print("proxy listening on %d, allowing: %s" % (args.port, ", ".join(sorted(args.allow)) or "(nothing)"), flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
