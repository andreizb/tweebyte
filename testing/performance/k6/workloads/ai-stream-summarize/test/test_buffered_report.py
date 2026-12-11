#!/usr/bin/env python3
"""Buffered TTFT/E2E headers and heap samples through to the report, on fixtures (no stack, no timed load).

Runs the REAL run_bench.sh + script.js (buffered W1, 3 rps, 6 s main) against sse_fixture_server.py, whose /buffered
answers carry X-Tweebyte-TTFT-Ms / X-Tweebyte-E2E-Ms exactly as both tweet-service stacks write them since #70 b67e05c
(String.format(Locale.ROOT, "%.3f", ms)), then the REAL analysis ingest + report in a decimal-comma JVM (ro-RO, as on a
Mac set to a Romanian or German region), and checks runs.csv / cells.csv:

  root-mvc      stack async (MVC pinned), decimal-point headers, a scrape with CPU and heap series; 1 in 5 requests
                rejected (503) and 1 in 5 an empty 200
  root-webflux  stack reactive, decimal-point headers, a scrape with CPU but WITHOUT heap series
  comma-mvc     decimal-comma headers ("123,456"), what both stacks sent before b67e05c in a decimal-comma JVM
  empty-mvc     every answer is an empty 200 carrying the backends' zero-token sentinel X-Tweebyte-TTFT-Ms: -1.000

  * every CSV row keeps the header's column count (no decimal comma splits a value)
  * TTFT in the report is the header value (123.456 ms) on both stacks: numeric, and from the header, not from k6's
    time to first byte (well under 100 ms on loopback)
  * a decimal-comma header, or no validated success at all, leaves TTFT empty (unavailable): never 0, never -1
  * E2E in the report is the client-measured duration; the X-Tweebyte-E2E-Ms header (234.567 ms) is not read
  * heap: numeric where the scrape has jvm_memory_* heap series, EMPTY (unavailable) where it has none, while CPU
    stays numeric; the raw resources.csv records NaN, not 0

    python3 test/test_buffered_report.py --k6 /path/to/k6 --out-dir <dir>
Needs k6 v1.7.1, python3, JDK 21 (JAVA_HOME) and the analysis jar; the jar is (re)built with Maven when it is missing
or older than the analysis sources. Port 54321 must be free (the driver's seeding check; a psql shim answers it).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
W = HERE.parent
REPO = W.parents[4]
RUN_BENCH = REPO / "testing/performance/k6/run_bench.sh"
ANALYSIS = W / "analysis"
JAR = ANALYSIS / "target" / "analysis-0.0.1-SNAPSHOT.jar"
sys.path.insert(0, str(W / "fixtures"))
import smoke_run_bench as S  # noqa: E402  (dummy_db_port, wait_up)

TTFT_HEADER_MS, E2E_HEADER_MS = 123.456, 234.567
JVM_LOCALE = ["-Duser.language=ro", "-Duser.country=RO"]
CPU = "process_cpu_usage 0.25\n"
# used heap 100 MiB + 50 MiB = 150 MB, committed 150 MiB + 50 MiB = 200 MB; nonheap must not be counted
HEAP = ('jvm_memory_used_bytes{area="heap",id="G1 Eden Space"} 1.048576E8\n'
        'jvm_memory_used_bytes{area="heap",id="G1 Old Gen"} 5.24288E7\n'
        'jvm_memory_used_bytes{area="nonheap",id="Metaspace"} 9.9E7\n'
        'jvm_memory_committed_bytes{area="heap",id="G1 Eden Space"} 1.572864E8\n'
        'jvm_memory_committed_bytes{area="heap",id="G1 Old Gen"} 5.24288E7\n'
        'jvm_memory_committed_bytes{area="nonheap",id="Metaspace"} 1.0E8\n')
# name, stack, dispatch mode, campaign label, base scrape, heap series?, fixture control words
CASES = [
    ("root-mvc", "async", "pinned", "hdr-root", "async-pinned.prom", True, "saturate"),
    ("root-webflux", "reactive", "", "hdr-root", "reactive.prom", False, ""),
    ("comma-mvc", "async", "pinned", "hdr-comma", "async-pinned.prom", True, "headers-comma"),
    ("empty-mvc", "async", "pinned", "hdr-empty", "async-pinned.prom", True, "buffered-empty"),
]
HEAP_COLS = ("heap_used_avg_mb", "heap_used_max_mb", "heap_committed_avg_mb", "heap_committed_max_mb")


def java() -> str:
    jh = os.environ.get("JAVA_HOME")
    return str(Path(jh) / "bin" / "java") if jh else (shutil.which("java") or "java")


def ensure_jar() -> None:
    newest = max(p.stat().st_mtime for p in [ANALYSIS / "pom.xml", *ANALYSIS.joinpath("src/main").rglob("*.java")])
    if JAR.exists() and JAR.stat().st_mtime >= newest:
        return
    r = subprocess.run(["mvn", "-q", "-B", "-DskipTests", "package"], cwd=ANALYSIS, capture_output=True, text=True)
    if r.returncode != 0 or not JAR.exists():
        print(r.stdout[-2000:], r.stderr[-2000:])
        raise SystemExit("cannot build the analysis jar (needs Maven and JDK 21)")


def run_case(k6: str, port: int, out: Path, work: Path, shim: Path, case) -> None:
    name, stack, dispatch, campaign, base, heap, control = case
    prom = work / f"{name}.prom"
    prom.write_text((S.HERE / "prom" / base).read_text() + CPU + (HEAP if heap else ""))
    ctl = work / f"{name}.control"
    ctl.write_text(control)
    srv = subprocess.Popen([sys.executable, str(S.HERE / "sse_fixture_server.py"), "--port", str(port),
                            "--prom-file", str(prom), "--control-file", str(ctl),
                            "--buffered-ttft-ms", str(TTFT_HEADER_MS), "--buffered-e2e-ms", str(E2E_HEADER_MS)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        base_url = f"http://127.0.0.1:{port}"
        S.wait_up(base_url + "/actuator/health")
        env = dict(os.environ, PATH=f"{shim}:{os.environ['PATH']}", K6_BIN=k6, BENCHMARK_TOPOLOGY="native-local")
        cmd = [str(RUN_BENCH), "--workload", "ai-stream-summarize", "--base-url", base_url,
               "--actuator-url", base_url + "/actuator/prometheus", "--concurrencies", "3", "--runs", "1", "--first-run", "1",
               "--warmup", "4s", "--duration", "6s", "--collect-resources", "1", "--sample-every", "1",
               "--auto-prepare", "1", "--mode", "local", "--ai-workload", "W1", "--ai-workload-variant", "W1",
               "--ai-tokens-per-response", "150", "--ai-backend", "mock", "--ai-transport", "buffered",
               "--ai-target-rps", "3", "--ai-pool-size-tag", "400", "--ai-stack-tag", stack,
               "--ai-reject-policy-tag", "abort", "--ai-calibration-tag", "fixture", "--ai-campaign", campaign,
               "--ai-dispatch-mode", dispatch, "--ai-run-id", f"buffered.{name}", "--ai-ramp", "2",
               "--ai-graceful-stop", "5", "--ai-prealloc-vus", "100", "--ai-max-vus", "200", "--readiness-grace", "2",
               "--prom-poll-secs", "1", "--results-root", str(out / name)]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=240)
        (out / f"{name}.driver.out").write_text(r.stdout + r.stderr)
        if r.returncode != 0:
            print(r.stdout[-1500:], r.stderr[-1500:])
            raise SystemExit(f"{name}: run_bench.sh exited {r.returncode}")
    finally:
        srv.terminate()
        srv.wait(5)


def read_csv(p: Path):
    rows = list(csv.reader(p.open()))
    return rows[0], rows[1:]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--k6", default=os.environ.get("K6_BIN") or shutil.which("k6"))
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--port", type=int, default=19195)
    a = ap.parse_args()
    if not a.k6:
        raise SystemExit("k6 not found: pass --k6 or set K6_BIN (repo pins v1.7.1)")
    ensure_jar()
    out = a.out_dir
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="buffered-report-"))
    shim = work / "bin"
    shim.mkdir()
    (shim / "psql").write_text("#!/bin/sh\nexit 0\n")
    (shim / "psql").chmod((shim / "psql").stat().st_mode | stat.S_IEXEC)
    dbsock = S.dummy_db_port()
    try:
        for case in CASES:
            run_case(a.k6, a.port, out, work, shim, case)
    finally:
        dbsock.close()

    failures = []

    def check(name, cond, detail=""):
        print(("ok   - " if cond else "FAIL - ") + name + (f"  [{detail}]" if detail and not cond else ""))
        if not cond:
            failures.append(name)

    # the analysis runs in a decimal-comma JVM: prove the locale really formats "%.3f" with a comma there
    probe = work / "LocaleProbe.java"
    probe.write_text('public class LocaleProbe { public static void main(String[] a) { '
                     'System.out.print(String.format("%.3f", 1.25)); } }')
    got = subprocess.run([java(), *JVM_LOCALE, str(probe)], capture_output=True, text=True).stdout
    check("the analysis JVM uses a decimal-comma locale (ro-RO formats 1.25 as 1,250)", got == "1,250", got)
    ana = out / "analysis"
    ana.mkdir()
    for cmd in (["ingest", "--results-root", str(out), "--out", str(ana / "runs.csv")],
                ["report", "--runs-csv", str(ana / "runs.csv"), "--out", str(ana / "cells.csv"), "--bootstrap-samples", "200"]):
        r = subprocess.run([java(), *JVM_LOCALE, "-jar", str(JAR), *cmd], capture_output=True, text=True)
        (ana / f"{cmd[0]}.log").write_text(r.stdout + r.stderr)
        check(f"analysis {cmd[0]} exits 0 in the decimal-comma JVM", r.returncode == 0, (r.stdout + r.stderr)[-600:])
    if failures:
        print(f"---- {len(failures)} failure(s)")
        return 1

    hdr, body = read_csv(ana / "runs.csv")
    chdr, cbody = read_csv(ana / "cells.csv")
    check("runs.csv: every row has the header's column count", body and all(len(r) == len(hdr) for r in body),
          [len(r) for r in body])
    check("cells.csv: every row has the header's column count", cbody and all(len(r) == len(chdr) for r in cbody),
          [len(r) for r in cbody])
    runs = {r[hdr.index("run_id")]: dict(zip(hdr, r)) for r in body}
    cells = {(c["campaign"], c["stack"]): c for c in (dict(zip(chdr, r)) for r in cbody)}
    check("one ingested run per case", sorted(runs) == sorted(f"buffered.{c[0]}" for c in CASES), sorted(runs))
    ttft = ("ttft_p50", "ttft_p95", "ttft_p99")
    for name, stack in (("root-mvc", "async"), ("root-webflux", "reactive")):
        r = runs.get(f"buffered.{name}", {})
        check(f"{name}: run TTFT p50/p95/p99 are the header value 123.456 ms", [r.get(c) for c in ttft] == ["123.456"] * 3,
              [r.get(c) for c in ttft])
        c = cells.get(("hdr-root", stack), {})
        check(f"{name}: cell ttft_p99_mean is 123.456", c.get("ttft_p99_mean") == "123.456", c.get("ttft_p99_mean"))
        e2e = [float(r[x]) for x in ("e2e_p50", "e2e_p99", "success_p99") if r.get(x)]
        check(f"{name}: E2E is the client-measured duration (numeric, < 100 ms), not the 234.567 ms E2E header",
              len(e2e) == 3 and all(v < 100 for v in e2e), [r.get(x) for x in ("e2e_p50", "e2e_p99", "success_p99")])
        check(f"{name}: validated successes recorded", int(r.get("success_count") or 0) > 0, r.get("success_count"))
    r = runs.get("buffered.root-mvc", {})
    check("root-mvc: the saturated run also has 503s and empty 200s, outside the TTFT statistics",
          int(r.get("err_http_5xx") or 0) > 0 and int(r.get("err_incomplete") or 0) > 0,
          (r.get("err_http_5xx"), r.get("err_incomplete")))
    r = runs.get("buffered.comma-mvc", {})
    check("comma-mvc: a decimal-comma TTFT header leaves TTFT unavailable (empty), not 0",
          [r.get(c) for c in ttft] == ["", "", ""] and int(r.get("success_count") or 0) > 0,
          ([r.get(c) for c in ttft], r.get("success_count")))
    check("comma-mvc: its cell's ttft_p99_mean is empty", cells.get(("hdr-comma", "async"), {}).get("ttft_p99_mean") == "",
          cells.get(("hdr-comma", "async"), {}).get("ttft_p99_mean"))
    r = runs.get("buffered.empty-mvc", {})
    check("empty-mvc: the -1.000 zero-token sentinel never becomes a TTFT (no success, TTFT empty)",
          r.get("success_count") == "0" and [r.get(c) for c in ttft] == ["", "", ""],
          (r.get("success_count"), [r.get(c) for c in ttft]))
    for name in ("root-mvc", "root-webflux"):
        summ = next((out / name).glob("results_*/3_1.txt")).read_text()
        summary = json.loads(summ[summ.index('{\n  "schema"'):summ.rindex("}") + 1])
        check(f"{name}: k6 summary labels buffered TTFT as the server header", summary.get("ttft_basis") == "x_tweebyte_ttft_ms_header",
              summary.get("ttft_basis"))

    # heap: numeric with the series, unavailable without it; CPU unaffected
    c = cells.get(("hdr-root", "async"), {})
    check("root-mvc: heap used 150 MB and committed 200 MB (heap areas only)",
          [c.get(x) for x in HEAP_COLS] == ["150.000", "150.000", "200.000", "200.000"], [c.get(x) for x in HEAP_COLS])
    check("root-mvc: CPU 25 %", c.get("cpu_avg") == "25.000", c.get("cpu_avg"))
    c = cells.get(("hdr-root", "reactive"), {})
    check("root-webflux: no heap series -> heap columns EMPTY (unavailable), not 0", [c.get(x) for x in HEAP_COLS] == [""] * 4,
          [c.get(x) for x in HEAP_COLS])
    check("root-webflux: CPU stays numeric when heap is missing", c.get("cpu_avg") == "25.000" and int(c.get("resource_samples") or 0) > 0,
          (c.get("cpu_avg"), c.get("resource_samples")))
    res = list(csv.DictReader(next((out / "root-webflux").glob("results_*/3_1_resources.csv")).open()))
    check("root-webflux: resources.csv records heap as NaN, never 0",
          res and all(x[k] == "NaN" for x in res for k in ("heap_used_bytes", "heap_used_mb", "heap_committed_bytes", "heap_committed_mb"))
          and all(x["cpu_usage_pct"] == "25.000" for x in res), res[:2])
    drv = (out / "root-webflux.driver.out").read_text()
    check("root-webflux: the driver summary keeps CPU and reports heap as '-' (unavailable)",
          "avg_cpu_pct=25.00" in drv and "avg_heap_mb=-" in drv and "max_heap_committed_mb=-" in drv)
    print(f"---- {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
