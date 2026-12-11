#!/usr/bin/env python3
"""Regenerate test/fixtures/sse-vectors.json (shared by the Node and k6 validator tests).

The vectors are generated, not hand-typed, so every body is exactly what the backend's wire
format produces: `data:<token>\\n\\n` events, W2 tool event `data:[tool:benchmark_user]`.
Run:  python3 test/make-vectors.py > test/fixtures/sse-vectors.json
"""
import json


def ev(data):
    return f"data:{data}\n\n"


def tokens(n, mock=True):
    return [f"tok{i} " for i in range(n)]


def stream(toks, tool_after=None, tool="[tool:benchmark_user]"):
    out = list(toks)
    if tool_after is not None:
        out = out[:tool_after] + [tool] + out[tool_after:]
    return "".join(ev(x) for x in out)


def case(name, cfg, body, expect, status=200, ct="text/event-stream", error=""):
    return {"name": name, "cfg": cfg, "status": status, "contentType": ct, "body": body,
            "error": error, "expect": expect}


W2 = {"workload": "W2", "transport": "sse", "backend": "mock", "tokensPerResponse": 150,
      "mockTokens": 150, "toolAfter": 75, "toolUser": "benchmark_user"}
W1 = dict(W2, workload="W1")
W0 = dict(W2, workload="W0", mockTokens=150)
LIVE_W1 = dict(W1, backend="live", tokensPerResponse=200)
LIVE_W2 = dict(W2, backend="live", tokensPerResponse=200)
BUF = dict(W1, transport="buffered")
SHORT_W2 = dict(W2, tokensPerResponse=64)

full = stream(tokens(150), 75)
vectors = [
    case("w2-complete", W2, full, {"outcome": "success", "why": "", "events": 151, "tokens": 150, "tools": 1, "toolIndex": 75, "basis": "event-count"}),
    case("w2-truncated-clean-200", W2, "".join(ev(x) for x in (tokens(150)[:75] + ["[tool:benchmark_user]"] + tokens(150)[75:100])), {"outcome": "incomplete", "why": "short_stream"}),
    case("w2-truncated-before-tool", W2, stream(tokens(40)), {"outcome": "incomplete", "why": "tool_missing"}),
    case("w2-partial-last-event", W2, full[:-len("data:tok149 \n\n")] + "data:to", {"outcome": "incomplete", "why": "partial_event"}),
    case("w2-tool-missing", W2, stream(tokens(150)), {"outcome": "incomplete", "why": "tool_missing"}),
    case("w2-tool-first", W2, stream(tokens(150), 0), {"outcome": "incomplete", "why": "tool_order"}),
    case("w2-tool-late", W2, stream(tokens(150), 120), {"outcome": "incomplete", "why": "tool_order"}),
    case("w2-tool-last-nothing-after", W2, stream(tokens(75), 75), {"outcome": "incomplete", "why": "tool_order"}),
    case("w2-tool-duplicate", W2, stream(tokens(150), 75) + ev("[tool:benchmark_user]"), {"outcome": "incomplete", "why": "tool_duplicate"}),
    case("w2-wrong-tool-user", W2, stream(tokens(150), 75, "[tool:someone_else]"), {"outcome": "incomplete", "why": "tool_payload"}),
    case("w2-empty-200", W2, "", {"outcome": "incomplete", "why": "empty"}),
    case("w2-wrong-content-type", W2, full, {"outcome": "incomplete", "why": "content_type"}, ct="application/json"),
    case("w2-named-event-error", W2, "event:error\ndata:boom\n\n", {"outcome": "incomplete", "why": "unexpected_event_type"}),
    case("w2-crlf-complete", W2, full.replace("\n", "\r\n"), {"outcome": "success", "events": 151}),
    case("w2-comment-lines-ignored", W2, ": keepalive\n" + full, {"outcome": "success"}),
    case("w2-short-config-no-tool-expected", SHORT_W2, stream(tokens(64)), {"outcome": "success", "tools": 0, "events": 64}),
    case("w2-short-config-unexpected-tool", SHORT_W2, stream(tokens(64), 75), {"outcome": "incomplete", "why": "unexpected_tool_event"}),
    case("w1-complete", W1, stream(tokens(150)), {"outcome": "success", "events": 150, "tools": 0}),
    case("w1-short", W1, stream(tokens(149)), {"outcome": "incomplete", "why": "short_stream"}),
    case("w1-long", W1, stream(tokens(151)), {"outcome": "incomplete", "why": "long_stream"}),
    case("w1-unexpected-tool", W1, stream(tokens(150), 75), {"outcome": "incomplete", "why": "unexpected_tool_event"}),
    case("w0-complete", W0, stream([f"w{i}" for i in range(150)]), {"outcome": "success", "events": 150}),
    case("w0-truncated", W0, stream([f"w{i}" for i in range(20)]), {"outcome": "incomplete", "why": "short_stream"}),
    case("buffered-complete", BUF, json.dumps({"response": "".join(t for t in tokens(150))}), {"outcome": "success", "basis": "json-body"}, ct="application/json"),
    case("buffered-short", BUF, json.dumps({"response": "".join(tokens(10))}), {"outcome": "incomplete", "why": "short_response"}, ct="application/json"),
    case("buffered-empty", BUF, json.dumps({"response": ""}), {"outcome": "incomplete", "why": "empty_response"}, ct="application/json"),
    case("buffered-bad-json", BUF, "{nope", {"outcome": "incomplete", "why": "bad_json"}, ct="application/json"),
    case("live-w1-clean", LIVE_W1, stream(tokens(37)), {"outcome": "success", "basis": "clean-termination"}),
    case("live-w1-partial", LIVE_W1, stream(tokens(37))[:-5], {"outcome": "incomplete", "why": "partial_event"}),
    case("live-w2-with-tool", LIVE_W2, stream(tokens(120), 75), {"outcome": "success", "basis": "clean-termination"}),
    case("live-w2-too-short-for-tool", LIVE_W2, stream(tokens(30)), {"outcome": "indeterminate", "why": "tool_not_exercised"}),
    case("live-w2-tool-misplaced", LIVE_W2, stream(tokens(120), 10), {"outcome": "incomplete", "why": "tool_order"}),
    case("status-503", W2, "", {"outcome": "http_5xx", "why": "status"}, status=503),
    case("transport-eof-mid-stream", W2, stream(tokens(40)), {"outcome": "eof", "why": "transport"}, status=0, error="unexpected EOF"),
]
print(json.dumps(vectors, indent=1))
