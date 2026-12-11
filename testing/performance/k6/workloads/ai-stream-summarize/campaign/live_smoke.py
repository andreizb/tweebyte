#!/usr/bin/env python3
"""Short native Qwen smoke check for the live probe (stdlib only; no load, a handful of requests).

Run it on the Mac after `realism-backend.sh up` and before the pilot or the campaign:

    LIVE_LLM_BASE_URL=http://127.0.0.1:8081 LIVE_LLM_MODEL=<dir of Qwen3.5-4B-MLX-4bit> \\
      python3 testing/performance/k6/workloads/ai-stream-summarize/campaign/live_smoke.py --out <dir>
    # once the stack runs with AI_BACKEND=live, also through tweet-service (one W1 request):
    ... live_smoke.py --out <dir> --through-sut http://localhost:9092

Checks (each prints ok/FAIL; exit 0 only when all pass):
  * LIVE_LLM_BASE_URL is a loopback URL and LIVE_LLM_MODEL is an existing directory (native-local, no remote inference)
  * LIVE_LLM_MODEL is the repository's model pin (testing/performance/README.md): sha256 of model.safetensors and
    config.json and, for a Hugging Face cache snapshot, the pinned revision
  * the model port is served by a host process, not Docker (lsof; reported as unverifiable when lsof is missing)
  * GET /v1/models answers 200
  * POST /v1/chat/completions (stream=true, the probe's short prompt, max_tokens 32) answers 200, streams at least one
    `content` delta and ends with [DONE]; a stream of only `reasoning` deltas fails (start mlx_lm.server with
    --chat-template-args '{"enable_thinking": false}', as realism-backend.sh does)
  * with --through-sut: one W1 SSE request to tweet-service returns at least one data event and ends cleanly
Writes <out>/live-smoke.json with the versions and revision it could read (mlx-lm/mlx/transformers from the realism venv,
the model revision, the served model ids) and the timings: http_ttfb_ms is the HTTP time to first byte (a proxy for
TTFT); first_content_ms is the first content delta.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import plan as P  # noqa: E402


def stream_post(url: str, body: dict, accept: str, timeout: float = 120.0):
    """POST and read an SSE response. Returns (status, http_ttfb_ms, first_data_ms, total_ms, [data payloads])."""
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": accept})
    t0 = time.monotonic()
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        return e.code, (time.monotonic() - t0) * 1000, None, (time.monotonic() - t0) * 1000, []
    ttfb = (time.monotonic() - t0) * 1000
    first, datas = None, []
    with resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("data:"):
                if first is None:
                    first = (time.monotonic() - t0) * 1000
                datas.append(line[5:].lstrip(" "))
    return resp.status, ttfb, first, (time.monotonic() - t0) * 1000, datas


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--through-sut", default="", help="tweet-service base URL for one W1 request (stack with AI_BACKEND=live)")
    ap.add_argument("--max-tokens", type=int, default=32)
    ap.add_argument("--model-pin", type=Path, default=None,
                    help="JSON pin {hf_revision, sha256: {file: digest}} instead of the repository pin (tests only; the "
                         "campaign preflight always checks the repository pin)")
    a = ap.parse_args(argv)
    env = os.environ
    base, model = env.get("LIVE_LLM_BASE_URL", ""), env.get("LIVE_LLM_MODEL", "")
    prompt = P.jload("prompts.json")["short"]
    rec = {"recorded_utc": P.utc_now(), "host": platform.platform(), "base_url": base, "model_path": model,
           "model_revision": P.model_revision(model), "checks": []}
    venv = Path(env.get("REALISM_BACKEND_VENV") or P.REPO / "deployment" / ".venv-realism") / "bin" / "python"
    for dist in ("mlx-lm", "mlx", "transformers"):
        rec[dist.replace("-", "_")] = (P.first_line([str(venv), "-c", f"import importlib.metadata as m; print(m.version('{dist}'))"])
                                       if venv.exists() else None)
    failures = 0

    def check(name, ok, detail=""):
        nonlocal failures
        rec["checks"].append({"check": name, "ok": bool(ok), "detail": detail})
        print(("ok   - " if ok else "FAIL - ") + name + (f" [{detail}]" if detail else ""))
        failures += 0 if ok else 1

    check("LIVE_LLM_BASE_URL is a loopback URL (no remote inference)", P.is_loopback_url(base), base or "unset")
    check("LIVE_LLM_MODEL is an existing model directory", bool(model) and Path(model).is_dir(), model or "unset")
    if model and Path(model).is_dir():
        pin = json.loads(a.model_pin.read_text()) if a.model_pin else P.MODEL_PIN
        bad = P.check_model_pin(model, pin)
        rec["model_pin"] = {"repo": pin.get("repo"), "hf_revision": pin["hf_revision"], "source": str(a.model_pin or
                            "repository pin (testing/performance/README.md)"), "problems": bad}
        check(f"LIVE_LLM_MODEL matches the model pin {pin.get('repo')}@{pin['hf_revision'][:12]}", not bad,
              "; ".join(bad) or "sha256 of " + ", ".join(sorted(pin["sha256"])) + " match")
    if P.is_loopback_url(base):
        port = str(urllib.parse.urlsplit(base).port or 80)
        lsof = subprocess.run(["bash", "-c", 'source "$1"; preflight_native_listener "$2" mlx_lm.server', "_",
                               str(HERE.parent / "lib" / "preflight.sh"), port], capture_output=True, text=True)
        if lsof.returncode == 2:
            print(f"WARN - {lsof.stderr.strip()}")
        else:
            check(f"model port :{port} is a host process, not Docker", lsof.returncode == 0,
                  (lsof.stdout or lsof.stderr).strip())
        try:
            body = json.loads(urllib.request.urlopen(base.rstrip("/") + "/v1/models", timeout=5).read())
            rec["served_models"] = sorted(str(m.get("id")) for m in body.get("data", []))
            check("GET /v1/models answers 200", True, ", ".join(rec["served_models"]))
        except Exception as e:
            check("GET /v1/models answers 200", False, f"{type(e).__name__}: {e}")
        status, ttfb, first, total, datas = stream_post(
            base.rstrip("/") + "/v1/chat/completions",
            {"model": model, "stream": True, "max_tokens": a.max_tokens, "messages": [{"role": "user", "content": prompt}]},
            "text/event-stream")
        content = reasoning = 0
        for d in datas:
            if d == "[DONE]":
                continue
            try:
                delta = json.loads(d)["choices"][0].get("delta", {})
            except (ValueError, KeyError, IndexError):
                continue
            content += 1 if delta.get("content") else 0
            reasoning += 1 if delta.get("reasoning") or delta.get("reasoning_content") else 0
        rec["model_stream"] = {"status": status, "http_ttfb_ms": round(ttfb, 1),
                               "first_content_ms": round(first, 1) if first else None, "total_ms": round(total, 1),
                               "content_deltas": content, "reasoning_deltas": reasoning, "done": "[DONE]" in datas}
        check("streamed chat completion: 200, content deltas, [DONE]",
              status == 200 and content > 0 and "[DONE]" in datas, json.dumps(rec["model_stream"]))
        if reasoning and not content:
            print("     the model streamed reasoning only: start mlx_lm.server with --chat-template-args "
                  "'{\"enable_thinking\": false}' (realism-backend.sh does)")
    if a.through_sut:
        url = (f"{a.through_sut.rstrip('/')}/tweets/ai/users/{P.BENCH_USER_ID}/conversations/{uuid.uuid4()}/summarize")
        status, ttfb, first, total, datas = stream_post(url, {"prompt": prompt}, "text/event-stream")
        rec["sut_stream"] = {"status": status, "http_ttfb_ms": round(ttfb, 1), "total_ms": round(total, 1),
                             "data_events": len(datas)}
        check("one W1 request through tweet-service streams data events", status == 200 and len(datas) > 0,
              json.dumps(rec["sut_stream"]))
    rec["result"] = "PASS" if failures == 0 else "FAIL"
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "live-smoke.json").write_text(json.dumps(rec, indent=2) + "\n")
    print(f"---- {rec['result']} ({failures} failure(s)); receipt {a.out / 'live-smoke.json'}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
