#!/usr/bin/env python3
"""Build a synthetic MIXED-ARM campaign result tree (async-pinned, async-handoff, reactive) for figure tests.

Layout mirrors the campaign: <root>/runs/<run_id>/attempt-<n>/results_ai_stream_summarize_<ts>_<rand>/<c>_<i>{.txt,_outcomes.jsonl,_prom.csv,_validation.txt}
with provenance.json per attempt. One extra FAILED attempt is created that every consumer must skip.

async-pinned and reactive runs also get <c>_<i>_resources.csv (the run_bench.sh sampler format) with a known
CPU/heap value inside the main window, a NaN sample inside it, and outliers (99 % CPU, 9999 MB heap) just
before and after it. Windowed aggregation must therefore return exactly RESOURCES[arm](rps). async-handoff runs
have no resources file, so their CPU/heap cells must stay EMPTY (missing), never 0.

  python3 fixtures/make_mixed_arm_tree.py <root>
"""
import json
import os
import shutil
import sys
from datetime import datetime, timezone

T0 = 1_800_000_000_000
RATES = (50, 100, 150, 200)
# (rps) -> residency of a completed stream (s) and mean occupied workers, per arm. Busy seconds accrue only
# inside the main window, so a whole-run average would read lower than the main-window value.
PINNED = {50: (2.0, 100), 100: (2.0, 200), 150: (2.1, 300), 200: (3.5, 390)}
HANDOFF = {50: (0.2, 12), 100: (0.2, 25), 150: (0.2, 38), 200: (0.2, 50)}
# arm -> rps -> (CPU %, heap used MB) sampled inside the main window
RESOURCES = {"async-pinned": lambda rps: (10 + rps / 10, 300 + rps), "reactive": lambda rps: (4 + rps / 50, 120 + rps / 10)}
MAIN_MS = 100000


def write_resources(path, rps, rep, cpu, heap):
    rows = ["ts_iso,concurrency,run,cpu_usage_pct,heap_used_bytes,heap_used_mb,heap_committed_bytes,heap_committed_mb"]
    for k in range(-10, 111, 5):                     # seconds relative to the main-window start
        ts = datetime.fromtimestamp(T0 / 1000 + k, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        inside = 0 <= k * 1000 <= MAIN_MS
        if inside and k == 50:
            c, h = "NaN", "NaN"                     # a failed scrape: skipped, never read as 0
        else:
            c, h = (cpu, heap) if inside else (99.0, 9999.0)
        hb = "NaN" if h == "NaN" else str(int(float(h) * 1024 * 1024))
        rows.append(f"{ts},{rps},{rep},{c},{hb},{h},{hb},{h}")
    open(path, "w").write("\n".join(rows) + "\n")


def build(root):
    shutil.rmtree(root, ignore_errors=True)

    def make(stack, arm, rps, n, res_s, workers, attempt=1, status="ok", rep=1):
        run_id = f"primary.W1.{stack if not arm else 'async-' + arm}.sse.r{rps}.p400.k150.canonical.mock.n{rep}"
        d = f"{root}/runs/{run_id}/attempt-{attempt}"
        r = f"{d}/results_ai_stream_summarize_20261205_12{attempt:02d}00_Ab{rps}{rep}"
        os.makedirs(r, exist_ok=True)
        json.dump({"run_id": run_id, "attempt": attempt, "status": status}, open(f"{d}/provenance.json", "w"))
        ends, lines = [], [json.dumps({"k": "w", "sc": "m", "t0": T0, "dur_ms": 100000, "ramp_s": 20, "warm_s": 60, "grace_s": 60})]
        for i in range(n):
            s = T0 + 1000 + i * (90000 // n)
            e = s + (int(res_s * 1000) if res_s * 1000 < 90000 else 500)
            ends.append(e)
            lines.append(json.dumps({"k": "r", "sc": "m", "s": s, "e": e, "d": e - s, "st": 200, "o": "success", "w": "", "bs": "event-count",
                                     "ev": 150, "tk": 150, "tl": 0, "ti": -1, "cp": "m", "ttft": 1, "by": 1, "ec": 0}))
        open(f"{r}/{rps}_{rep}_outcomes.jsonl", "w").write("\n".join(lines) + "\n")
        summ = {"schema": 2, "workload": "W1", "workload_variant": "W1", "transport": "sse", "cancel_rate": 0, "target_rps": rps,
                "mock_tokens": 150, "mock_itl_ms": 11, "tokens_per_response": 150, "prompt_variant": "canonical", "ai_backend": "mock",
                "prompt_chars": 1, "prompt_approx_tokens": 1, "pool_size": "400", "stack": stack, "dispatch_mode": arm, "run_id": run_id,
                "rep": str(rep), "reject_policy": "abort", "calibration_tag": "t", "campaign": "mixed-arm-fixture",
                "phase_secs": {"ramp": 20, "warmup": 60, "graceful_stop": 60, "main": 100, "main_start_offset": 140},
                "requests": n, "errors": 0, "cancels": 0, "dropped": 0, "attempted_main": n, "interrupted_main": 0, "outcomes": {},
                "errors_by_type": {}, "success": {"count": n}, "ttft_ms": {}, "e2e_ms": {"p50": 1, "p95": 1, "p99": 1, "p999": 1},
                "e2e_failed_ms": {"count": 0}}
        open(f"{r}/{rps}_{rep}.txt", "w").write("k6 output\n" + json.dumps(summ, indent=2) + "\n")
        open(f"{r}/{rps}_{rep}_validation.txt", "w").write("cell_status=OK\n")
        hdr = ["t_secs", "pool_active", "queue_depth", "pool_size", "pool_max_size", "tasks_completed", "rejections_total",
               "reactive_in_flight", "reactive_completed", "worker_busy_s", f"term_w1_{arm}_completed", f"res_w1_{arm}_completed_count",
               f"res_w1_{arm}_completed_sum_s", "ai_e2e_success_count", "ts_ms"]
        rows = []
        for off in range(-3000, 103001, 1000):
            k = sum(1 for x in ends if x <= T0 + off)
            if stack == "async":
                v = [min(workers, 400) if off > 0 else 0, 0, 400, 400, 1000 + off * (50 if arm == "handoff" else 1), 0, "", "",
                     workers * min(max(0, off), MAIN_MS) / 1000, k, k, k * res_s, k]
            else:
                v = ["", "", "", "", "", "", min(50, k), k, "", "", "", "", k]
            rows.append(",".join([str(off // 1000)] + [str(x) for x in v] + [str(T0 + off)]))
        open(f"{r}/{rps}_{rep}_prom.csv", "w").write(",".join(hdr) + "\n" + "\n".join(rows) + "\n")
        label = "reactive" if stack == "reactive" else "async-" + arm
        if status == "ok" and label in RESOURCES:
            write_resources(f"{r}/{rps}_{rep}_resources.csv", rps, rep, *RESOURCES[label](rps))

    for rps in RATES:
        make("async", "pinned", rps, 60, *PINNED[rps])
        make("async", "handoff", rps, 60, *HANDOFF[rps])
        make("reactive", "", rps, 60, 2.0, 0)
    # a failed first attempt for one cell: must never appear in statistics or figures
    make("async", "pinned", 100, 7, 99.0, 1, attempt=0, status="failed", rep=1)


if __name__ == "__main__":
    build(sys.argv[1])
    print("mixed-arm tree built at", sys.argv[1])
