#!/usr/bin/env python3
"""Tiny local SSE fixture server for validating the AI-stream k6 contract check.

NOT a load target and NOT the application. It serves canned responses shaped like
tweet-service's AI endpoints so the REAL script.js (and its shared validator) can be
exercised against one complete W2 stream and deliberately broken HTTP 200 streams,
without booting the stack. Stdlib only (runs on the Mac pilot host and in CI).

Behaviour is selected by the {userId} path segment, so script.js needs no test hook:

  00000000-0000-0000-0000-000000000001  complete stream (the seeded benchmark user)
  00000000-0000-0000-0000-0000000000a1  truncated 200: HTTP-clean end after --cut events
  00000000-0000-0000-0000-0000000000a2  partial 200: ends mid-event (no blank line)
  00000000-0000-0000-0000-0000000000a3  reset 200: connection dropped mid-chunk
  00000000-0000-0000-0000-0000000000a4  W2 tool event missing (all tokens, no tool)
  00000000-0000-0000-0000-0000000000a5  W2 tool event out of order (tool first)

Wire format mirrors the backend: bare `data:<token>` events, no event names and no
terminal sentinel; W2 injects `data:[tool:benchmark_user]` after --tool-after tokens.

--control-file FILE is re-read on every request. When it contains `saturate`, the fixture imitates an
overloaded async stack for every user: of each 5 requests, one is rejected with HTTP 503 (AbortPolicy at
admission) and one is a truncated 200 (a write rejected after the 200); the rest are served normally.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VALID = "00000000-0000-0000-0000-000000000001"
MODES = {
    VALID: "valid",
    "00000000-0000-0000-0000-0000000000a1": "truncated",
    "00000000-0000-0000-0000-0000000000a2": "partial",
    "00000000-0000-0000-0000-0000000000a3": "reset",
    "00000000-0000-0000-0000-0000000000a4": "no-tool",
    "00000000-0000-0000-0000-0000000000a5": "tool-first",
}
ROUTE = re.compile(
    r"^/tweets/ai/users/(?P<user>[0-9a-fA-F-]{36})/conversations/[0-9a-fA-F-]{36}/"
    r"(?P<ep>summarize-with-tool|summarize|buffered|mock-stream)$")


class Config:
    prom_file = None   # optional Prometheus text served at /actuator/prometheus (mocked scrape)
    control_file = None  # optional; "saturate" => 503s and truncated 200s (see module docstring)
    tokens = 150
    tool_after = 75
    cut = 40
    itl_ms = 0.0


def _chunk(wfile, data: bytes) -> None:
    wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
    wfile.flush()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    log_lock = threading.Lock()
    served: list[dict] = []
    saturation_seq = 0

    def log_message(self, fmt, *args):  # quiet
        pass

    @staticmethod
    def _saturated() -> bool:
        if not Config.control_file:
            return False
        try:
            with open(Config.control_file) as fh:
                return fh.read().strip() == "saturate"
        except OSError:
            return False

    def _record(self, mode: str, endpoint: str) -> None:
        with Handler.log_lock:
            Handler.served.append({"mode": mode, "endpoint": endpoint, "t": time.time()})

    def do_GET(self):
        if self.path == "/__served":
            body = json.dumps(Handler.served).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/actuator/prometheus" and Config.prom_file:
            body = open(Config.prom_file, "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path in ("/actuator/health", "/actuator/health/"):
            body = b'{"status":"UP"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._serve()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self._serve()

    def _serve(self):
        path = self.path.split("?", 1)[0]
        m = ROUTE.match(path)
        if not m:
            self.send_error(404)
            return
        mode = MODES.get(m.group("user"), "valid")
        ep = m.group("ep")
        if self._saturated():
            with Handler.log_lock:
                Handler.saturation_seq += 1
                slot = Handler.saturation_seq % 5
            if slot == 0:
                self._record("rejected-503", ep)
                body = b"stream executor rejected the request"
                self.send_response(503)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if slot == 1:
                mode = "truncated"
        self._record(mode, ep)
        if ep == "buffered":
            words = " ".join(f"tok{i}" for i in range(Config.tokens)) + " "
            body = json.dumps({"response": words}).encode()
            if mode == "truncated":
                body = json.dumps({"response": ""}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        events = self._events(ep, mode)
        sent = 0
        for ev in events:
            if Config.itl_ms:
                time.sleep(Config.itl_ms / 1000.0)
            if mode == "truncated" and sent >= Config.cut:
                break
            if mode == "partial" and sent >= Config.cut:
                _chunk(self.wfile, b"data:par")  # no blank line: partial final event
                break
            if mode == "reset" and sent >= Config.cut:
                _chunk(self.wfile, b"data:wo")
                self.close_connection = True
                try:
                    self.wfile.flush()
                    self.connection.shutdown(2)
                except OSError:
                    pass
                return
            _chunk(self.wfile, f"data:{ev}\n\n".encode())
            sent += 1
        self.wfile.write(b"0\r\n\r\n")  # clean HTTP-level termination
        self.wfile.flush()

    @staticmethod
    def _events(ep: str, mode: str):
        toks = [f"tok{i} " if ep != "mock-stream" else f"tok{i}" for i in range(Config.tokens)]
        if ep != "summarize-with-tool" or mode == "no-tool":
            return toks
        tool = "[tool:benchmark_user]"
        if mode == "tool-first":
            return [tool] + toks
        return toks[:Config.tool_after] + [tool] + toks[Config.tool_after:]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=19092)
    ap.add_argument("--tokens", type=int, default=150)
    ap.add_argument("--tool-after", type=int, default=75)
    ap.add_argument("--cut", type=int, default=40, help="events sent before a broken stream breaks")
    ap.add_argument("--itl-ms", type=float, default=0.0)
    ap.add_argument("--prom-file", default=None, help="serve this file at /actuator/prometheus (mocked scrape)")
    ap.add_argument("--control-file", default=None, help="re-read per request; 'saturate' imitates an overloaded stack")
    args = ap.parse_args()
    Config.prom_file = args.prom_file
    Config.control_file = args.control_file
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("refusing to bind a non-loopback address", file=sys.stderr)
        return 2
    Config.tokens, Config.tool_after, Config.cut, Config.itl_ms = args.tokens, args.tool_after, args.cut, args.itl_ms
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"fixture listening on http://{args.host}:{args.port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
