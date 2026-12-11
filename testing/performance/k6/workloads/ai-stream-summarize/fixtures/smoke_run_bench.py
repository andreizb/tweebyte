#!/usr/bin/env python3
"""Wiring smoke test for k6/run_bench.sh against the local fixture (NO stack, NO database, NO load).

Runs the REAL driver and the REAL script.js once per case at 3 rps for ~10 s against
sse_fixture_server.py, with a no-op `psql` shim (the driver seeds the benchmark user before every
cell) and a mocked Prometheus page. It checks the artifacts the campaign relies on:

  <c>_<i>.txt                k6 summary JSON (schema 2)
  <c>_<i>_outcomes.jsonl.gz  raw per-request records (gzip'd after the run), no payloads
  <c>_<i>_prom.csv           spec-driven poller output with ts_ms and the corrected in-flight name
  <c>_<i>_resources.csv      sampler started at the MAIN window, not during warmup
  <c>_<i>_validation.txt     cell_status

    python3 fixtures/smoke_run_bench.py --k6 /path/to/k6 --out-dir /tmp/rb-smoke
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import re
import socket
import stat
import threading
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKLOAD = HERE.parent
REPO = WORKLOAD.parents[4]
RUN_BENCH = REPO / "testing/performance/k6/run_bench.sh"


def wait_up(url, secs=20):
    end = time.time() + secs
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=1).read()
            return
        except Exception:
            time.sleep(0.2)
    raise SystemExit(f"not up: {url}")


def dummy_db_port(port=54321):
    """bench_hygiene only checks that the user DB port accepts a TCP connection before calling psql
    (stubbed by the shim). Accept-and-close on that port; refuse to run if something real owns it."""
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        raise SystemExit(f"127.0.0.1:{port} is already in use (a real DB?); this smoke test must not run next to infra")
    sock.listen(8)
    def loop():
        while True:
            try:
                c, _ = sock.accept()
                c.close()
            except OSError:
                return
    threading.Thread(target=loop, daemon=True).start()
    return sock


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k6", required=True)
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--port", type=int, default=19093)
    args = ap.parse_args()
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    dbsock = dummy_db_port()
    shim = Path(tempfile.mkdtemp(prefix="psqlshim-"))
    (shim / "psql").write_text("#!/bin/sh\nexit 0\n")
    (shim / "psql").chmod((shim / "psql").stat().st_mode | stat.S_IEXEC)
    prom = HERE / "prom" / "async-pinned.prom"
    srv = subprocess.Popen([sys.executable, str(HERE / "sse_fixture_server.py"), "--port", str(args.port),
                            "--prom-file", str(prom)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    failures = []
    try:
        base = f"http://127.0.0.1:{args.port}"
        wait_up(base + "/actuator/health")
        env = dict(os.environ, PATH=f"{shim}:{os.environ['PATH']}", K6_BIN=args.k6, BENCHMARK_TOPOLOGY="native-local")
        cmd = [str(RUN_BENCH), "--workload", "ai-stream-summarize", "--base-url", base,
               "--actuator-url", base + "/actuator/prometheus", "--concurrencies", "3", "--runs", "1", "--first-run", "4",
               "--warmup", "4s", "--duration", "6s", "--collect-resources", "1", "--sample-every", "1",
               "--auto-prepare", "1", "--mode", "local", "--ai-workload", "W2", "--ai-workload-variant", "W2",
               "--ai-tokens-per-response", "150", "--ai-backend", "mock", "--ai-transport", "sse",
               "--ai-target-rps", "3", "--ai-pool-size-tag", "400", "--ai-stack-tag", "async",
               "--ai-reject-policy-tag", "abort", "--ai-calibration-tag", "smoke", "--ai-campaign", "smoke",
               "--ai-dispatch-mode", "pinned", "--ai-run-id", "smoke.W2.rep4", "--ai-ramp", "2", "--ai-graceful-stop", "5",
               "--ai-prealloc-vus", "100", "--ai-max-vus", "200", "--readiness-grace", "2", "--prom-poll-secs", "1",
               "--results-root", str(out)]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=180)
        (out / "driver.out").write_text(r.stdout + r.stderr)
        if r.returncode != 0:
            print(r.stdout[-1500:], r.stderr[-1500:])
            raise SystemExit(f"run_bench exit {r.returncode}")
    finally:
        srv.terminate()
        srv.wait(5)
        dbsock.close()

    rd = next(out.glob("results_*"))
    def check(name, cond, detail=""):
        print(("ok   - " if cond else "FAIL - ") + name + (f"  [{detail}]" if detail and not cond else ""))
        if not cond:
            failures.append(name)

    names = sorted(p.name for p in rd.iterdir())
    check("files carry the repetition number via --first-run (3_4.*)", all(f"3_4" in n for n in names if n[0].isdigit()), names)
    txt = (rd / "3_4.txt").read_text()
    summary = json.loads(txt[txt.index('{\n  "schema"'):txt.rindex("}") + 1])
    check("k6 summary is schema 2 and carries run identity", summary["schema"] == 2 and summary["run_id"] == "smoke.W2.rep4"
          and summary["dispatch_mode"] == "pinned" and summary["rep"] == "4", summary.get("run_id"))
    check("phase durations recorded", summary["phase_secs"] == {"ramp": 2, "warmup": 4, "graceful_stop": 5, "main": 6, "main_start_offset": 11}, summary["phase_secs"])
    check("prompt sha256 recorded", len(summary["prompt_sha256"]) == 64)
    gz = rd / "3_4_outcomes.jsonl.gz"
    check("raw outcomes captured and gzip'd", gz.exists() and not (rd / "3_4_outcomes.jsonl").exists())
    recs = [json.loads(l) for l in gzip.open(gz, "rt") if l.startswith("{")]
    rr = [x for x in recs if x["k"] == "r"]
    check("raw lines are bare JSON (--log-format raw)", len(recs) > 0)
    check("no payloads in records", all(set(x) <= {"k", "sc", "s", "e", "d", "st", "o", "w", "bs", "ev", "tk", "tl", "ti", "cp", "ttft", "by", "ec"} for x in rr))
    main_recs = [x for x in rr if x["sc"] == "m"]
    check("attempts == recorded main records", summary["attempted_main"] == len(main_recs) == summary["requests"],
          (summary["attempted_main"], len(main_recs), summary["requests"]))
    check("all validated successes (valid W2 stream)", all(x["o"] == "success" and x["tl"] == 1 and x["ti"] == 75 for x in main_recs))
    prom_rows = list(csv.DictReader(open(rd / "3_4_prom.csv")))
    check("prom.csv has absolute ts_ms", all(r["ts_ms"].isdigit() for r in prom_rows) and len(prom_rows) >= 5, len(prom_rows))
    check("prom.csv e2e success count scraped", prom_rows[0]["ai_e2e_success_count"] == "1500")
    check("prom.csv reads the final-contract MVC series (w2/pinned labels)",
          prom_rows[0]["term_w2_pinned_completed"] == "555" and prom_rows[0]["res_w2_pinned_completed_sum_s"] == "1665"
          and prom_rows[0]["worker_busy_s"] == "3600.25", prom_rows[0])
    check("prom.csv keeps non-applicable series empty (no reactive in-flight on MVC)", prom_rows[0]["reactive_in_flight"] == "")
    res = list(csv.DictReader(open(rd / "3_4_resources.csv")))
    t0 = next(x["t0"] for x in map(json.loads, (l for l in gzip.open(gz, "rt") if l.startswith('{"k":"w"') and '"sc":"m"' in l)))
    first_ts = time.mktime(time.strptime(res[0]["ts_iso"], "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
    check("resource sampler starts at the MAIN window (not during warmup)", first_ts * 1000 >= t0 - 2500, (first_ts * 1000 - t0))
    val = (rd / "3_4_validation.txt").read_text()
    check("validation sidecar written", "cell_status=" in val)
    check("validation sidecar records k6's own exit status", "\nk6_exit_code=0\n" in "\n" + val, val)
    meta = (rd / "run_metadata.env").read_text()
    check("run metadata records k6 version, run id, first_run", "k6_version=" in meta and "ai_run_id=smoke.W2.rep4" in meta and "first_run=4" in meta, meta)
    print(f"---- {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
