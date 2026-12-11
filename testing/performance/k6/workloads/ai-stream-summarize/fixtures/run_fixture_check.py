#!/usr/bin/env python3
"""Run the REAL script.js in actual k6 against the local SSE fixture, one W2 request per case.

This is a contract check, not a load test: 1 request per case (rate 1 for 1 s) plus 1-2 warmup
requests that are logged but excluded. It writes the same per-run artifacts run_bench.sh does
(<c>_<i>.txt = k6 stdout/summary JSON, <c>_<i>_outcomes.jsonl = raw per-request records) so the
Java ingest/report can then be pointed at --out-dir to prove that only the valid stream reaches
the exported success statistics.

  python3 fixtures/run_fixture_check.py --k6 "$(command -v k6)" --out-dir /tmp/w2-pilot \\
      --cases valid,truncated

Cases (see sse_fixture_server.py): valid truncated partial reset no-tool tool-first.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKLOAD = HERE.parent
USERS = {
    "valid": "00000000-0000-0000-0000-000000000001",
    "truncated": "00000000-0000-0000-0000-0000000000a1",
    "partial": "00000000-0000-0000-0000-0000000000a2",
    "reset": "00000000-0000-0000-0000-0000000000a3",
    "no-tool": "00000000-0000-0000-0000-0000000000a4",
    "tool-first": "00000000-0000-0000-0000-0000000000a5",
}


def wait_up(url: str, secs: float = 15.0) -> None:
    end = time.time() + secs
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=1).read()
            return
        except Exception:
            time.sleep(0.2)
    raise SystemExit(f"fixture did not come up at {url}")


def run_case(k6: str, base: str, out: Path, case: str, rep: int, workload: str) -> int:
    d = out / case
    d.mkdir(parents=True, exist_ok=True)
    stem = d / f"1_{rep}"
    env = dict(os.environ)
    env.update({
        "BASE_URL": base, "WORKLOAD": workload, "TRANSPORT": "sse", "TARGET_RPS": "1",
        "USER_ID": USERS[case], "RAMP_SECS": "1s", "WARMUP_SECS": "1s", "DURATION": "1s",
        "GRACEFUL_STOP": "3s", "REQ_TIMEOUT": "10s", "PREALLOC_VUS": "100", "MAX_VUS": "200",
        "TOKENS_PER_RESPONSE": "150", "MOCK_TOKENS": "150", "MOCK_ITL_MS": "11",
        "TOOL_AFTER_TOKENS": "75", "STACK_TAG": "async", "POOL_SIZE_TAG": "400",
        "REJECT_POLICY_TAG": "abort", "CAMPAIGN": "fixture-check",  # one shared cell: the report must separate good from bad inside it
        "CALIBRATION_TAG": "fixture", "RUN_ID": f"fixture.{workload}.{case}", "REP": str(rep),
        "DISPATCH_MODE": "", "AI_BACKEND_TAG": "mock",
    })
    cmd = [k6, "run", "--log-format", "raw", f"--console-output={stem}_outcomes.jsonl",
           str(WORKLOAD / "script.js")]
    with open(f"{stem}.txt", "w") as fh:
        rc = subprocess.run(cmd, env=env, stdout=fh, stderr=subprocess.STDOUT, timeout=120).returncode
    with open(f"{stem}_validation.txt", "w") as fh:
        fh.write("cell_status=OK\n")
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--k6", required=True)
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--cases", default="valid,truncated")
    ap.add_argument("--workload", default="W2", choices=["W0", "W1", "W2"])
    ap.add_argument("--port", type=int, default=19092)
    args = ap.parse_args()
    cases = [c for c in args.cases.split(",") if c]
    bad = [c for c in cases if c not in USERS]
    if bad:
        raise SystemExit(f"unknown cases: {bad}")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    srv = subprocess.Popen([sys.executable, str(HERE / "sse_fixture_server.py"), "--port", str(args.port)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        base = f"http://127.0.0.1:{args.port}"
        wait_up(f"{base}/actuator/health")
        for i, case in enumerate(cases, start=1):
            rc = run_case(args.k6, base, args.out_dir, case, i, args.workload)
            summary_ok = False
            txt = (args.out_dir / case / f"1_{i}.txt").read_text()
            start = txt.find('{\n  "schema"')
            if start >= 0:
                s = json.loads(txt[start:txt.index("\n}\n", start) + 2])
                summary_ok = True
                print(f"{case:10s} k6_exit={rc} attempted={s['attempted_main']} requests={s['requests']} "
                      f"success={s['outcomes']['success']} incomplete={s['outcomes']['incomplete']} "
                      f"errors={s['errors']} success_count={s['success']['count']}")
            if not summary_ok:
                print(f"{case}: no summary JSON found (k6_exit={rc})", file=sys.stderr)
                return 1
    finally:
        srv.terminate()
        srv.wait(5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
