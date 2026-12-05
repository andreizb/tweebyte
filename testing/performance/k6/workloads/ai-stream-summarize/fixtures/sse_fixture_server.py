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

--control-file FILE is re-read on every request; it holds space-separated words:
  saturate    imitates an overloaded async stack for every user: of each 5 requests, one is rejected with HTTP 503
              (AbortPolicy at admission) and one is a truncated 200 (a write rejected after the 200)
  user-down   GET /users/summary/<id> (the W2 tool user on user-service) answers 503
  model-down  GET /v1/models and POST /v1/chat/completions answer 503
  reasoning   /v1/chat/completions streams only `reasoning` deltas (Qwen thinking mode left on)
  buffered-empty  every /buffered answer is a 200 with an empty body (zero tokens)
  headers-comma   /buffered timing headers use a decimal comma ("123,456"), as both stacks wrote them before #70
                  b67e05c under a decimal-comma JVM default locale

/buffered answers carry X-Tweebyte-TTFT-Ms and X-Tweebyte-E2E-Ms exactly as both tweet-service stacks write them
since #70 b67e05c, String.format(Locale.ROOT, "%.3f", ms): the fixed --buffered-ttft-ms / --buffered-e2e-ms values,
and TTFT "-1.000" (the backends' zero-token sentinel) when the body is empty.

It also stands in for the two scoped dependencies: user-service (GET /users/summary/<id> -> {"userName":
"benchmark_user"}) and an OpenAI-compatible mlx_lm.server (GET /v1/models, POST /v1/chat/completions, streaming or
not), so the dependency checks and the live smoke check can be exercised offline.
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
    control_file = None  # optional; see the module docstring for the words it may contain
    model_id = "Qwen3.5-4B-MLX-4bit"
    tokens = 150
    tool_after = 75
    cut = 40
    itl_ms = 0.0
    buffered_ttft_ms = 123.456
    buffered_e2e_ms = 234.567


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
    def _control() -> set:
        if not Config.control_file:
            return set()
        try:
            with open(Config.control_file) as fh:
                return set(fh.read().split())
        except OSError:
            return set()

    @classmethod
    def _saturated(cls) -> bool:
        return "saturate" in cls._control()

    def _json(self, status: int, obj) -> None:
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _tool_user(self) -> bool:
        m = re.match(r"^/users/summary/([0-9a-fA-F-]{36})$", self.path)
        if not m:
            return False
        if "user-down" in self._control():
            self._json(503, {"status": "DOWN"})
        elif m.group(1) == VALID:
            self._json(200, {"id": VALID, "userName": "benchmark_user"})
        else:
            self._json(404, {"error": "not found"})
        return True

    def _model(self, body: bytes) -> bool:
        if self.path not in ("/v1/models", "/v1/chat/completions"):
            return False
        ctl = self._control()
        if "model-down" in ctl:
            self._json(503, {"error": "model server down"})
            return True
        if self.path == "/v1/models":
            self._json(200, {"object": "list", "data": [{"id": Config.model_id, "object": "model"}]})
            return True
        req = json.loads(body or b"{}")
        n = min(int(req.get("max_tokens") or 16), 16)
        key = "reasoning" if "reasoning" in ctl else "content"
        if not req.get("stream"):
            self._json(200, {"choices": [{"message": {"role": "assistant", key: " ".join(f"w{i}" for i in range(n))}}]})
            return True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for i in range(n):
            chunk = {"id": "fx", "object": "chat.completion.chunk", "model": Config.model_id,
                     "choices": [{"index": 0, "delta": {key: f"w{i} "}, "finish_reason": None}]}
            _chunk(self.wfile, f"data: {json.dumps(chunk)}\n\n".encode())
        _chunk(self.wfile, b"data: [DONE]\n\n")
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()
        return True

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
        if self._tool_user() or self._model(b""):
            return
        self._serve()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if self._model(body):
            return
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
        ctl = self._control()
        if ep == "buffered" and "buffered-empty" in ctl:
            mode = "truncated"
        self._record(mode, ep)
        if ep == "buffered":
            empty = mode == "truncated"
            words = "" if empty else " ".join(f"tok{i}" for i in range(Config.tokens)) + " "
            body = json.dumps({"response": words}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for name, ms in (("X-Tweebyte-TTFT-Ms", -1.0 if empty else Config.buffered_ttft_ms),
                             ("X-Tweebyte-E2E-Ms", Config.buffered_e2e_ms)):
                value = f"{ms:.3f}"
                self.send_header(name, value.replace(".", ",") if "headers-comma" in ctl else value)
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
    ap.add_argument("--control-file", default=None, help="re-read per request; see the module docstring")
    ap.add_argument("--model-id", default=Config.model_id, help="model id reported by /v1/models")
    ap.add_argument("--buffered-ttft-ms", type=float, default=Config.buffered_ttft_ms,
                    help="X-Tweebyte-TTFT-Ms value of a non-empty /buffered answer")
    ap.add_argument("--buffered-e2e-ms", type=float, default=Config.buffered_e2e_ms,
                    help="X-Tweebyte-E2E-Ms value of every /buffered answer")
    args = ap.parse_args()
    Config.prom_file = args.prom_file
    Config.control_file = args.control_file
    Config.model_id = args.model_id
    Config.buffered_ttft_ms, Config.buffered_e2e_ms = args.buffered_ttft_ms, args.buffered_e2e_ms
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
