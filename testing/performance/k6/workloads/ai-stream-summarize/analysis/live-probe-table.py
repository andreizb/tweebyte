#!/usr/bin/env python3
"""Record of the low-rate live prompt-length probe (RESULTS.md 4.6 rebuilt natively), from an ingest runs.csv.

One row per live run (ai_backend=live) and one summary row per (prompt, arm), with the exact protocol each run
used and what it measured:

  endpoint, offered_rps, warmup_s, main_s   the run's own k6 summary (phase_secs) and cell metadata
  attempts                                  iterations started in the main window (attempted_main)
  validated_completions                     validated successful streams started in main (success_count)
  completed_in_main / completed_in_drain    of those, finished inside / after the main window
  failures                                  failed requests started in main, total and by class
  indeterminate, interrupted                neither success nor failure / killed at gracefulStop
  success_e2e_p50_ms, success_e2e_p99_ms    end-to-end latency of the validated successes
  http_ttfb_p50_ms, http_ttfb_p99_ms        k6 timings.waiting of the validated successes: HTTP TTFB, a PROXY for TTFT
                                            (the server may commit headers before the first token)

Missing values stay empty, never 0. Stdlib only.

  python3 live-probe-table.py --runs-csv <analysis/runs.csv> --out <analysis/live-probe.csv>
"""
import argparse
import csv
import json
import sys
from collections import OrderedDict
from pathlib import Path

FAILURE_CLASSES = ["http_4xx", "http_5xx", "incomplete", "req_timeout", "dial_timeout", "conn_reset", "conn_refused",
                   "eof", "addr_unavail", "lgen", "other"]
PROMPTS = {"short": 0, "medium": 1, "long": 2}
ENDPOINTS = {("W1", "sse"): "W1 POST .../summarize (SSE)", ("W2", "sse"): "W2 POST .../summarize-with-tool (SSE)",
             ("W1", "buffered"): "W1 POST .../buffered (JSON)"}


def summary_of(source_file):
    try:
        text = Path(source_file).read_text()
    except OSError:
        return {}
    dec, pos = json.JSONDecoder(), text.find("{")
    while pos >= 0:
        try:
            obj, _ = dec.raw_decode(text[pos:])
            if isinstance(obj, dict) and "schema" in obj:
                return obj
        except ValueError:
            pass
        pos = text.find("{", pos + 1)
    return {}


def arm_of(r):
    if r.get("stack") == "async":
        return "async-handoff" if r.get("dispatch_mode") == "handoff" else "async-pinned"
    return r.get("stack", "")


def ival(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def build(rows):
    out = []
    for r in rows:
        if r.get("ai_backend") != "live":
            continue
        s = summary_of(r.get("source_file", ""))
        ph = s.get("phase_secs", {})
        fails = OrderedDict((c, ival(r.get("err_" + c)) or 0) for c in FAILURE_CLASSES)
        out.append(OrderedDict([
            ("prompt", r.get("prompt_variant", "")), ("arm", arm_of(r)), ("rep", r.get("rep", "")), ("run_id", r.get("run_id", "")),
            ("campaign", r.get("campaign", "")),
            ("endpoint", ENDPOINTS.get((r.get("workload"), r.get("transport")), f"{r.get('workload')} {r.get('transport')}")),
            ("prompt_chars", r.get("prompt_chars", "")), ("max_tokens", r.get("tokens_per_response", "")),
            ("offered_rps", r.get("target_rps", "")),
            ("warmup_s", ph.get("warmup", "")), ("main_s", r.get("main_secs") or ph.get("main", "")),
            ("attempts", r.get("attempted_main", "")), ("attempted_rps", r.get("attempted_rps", "")),
            ("validated_completions", r.get("success_count", "")),
            ("completed_in_main", r.get("main_success_done", "")), ("completed_in_drain", r.get("drain_success_done", "")),
            ("failures", r.get("errors", "")),
            *[("fail_" + c, n) for c, n in fails.items()],
            ("indeterminate", r.get("out_indeterminate", "")), ("interrupted", r.get("interrupted_main", "")),
            ("success_e2e_p50_ms", r.get("success_p50", "")), ("success_e2e_p99_ms", r.get("success_p99", "")),
            ("http_ttfb_p50_ms", r.get("ttft_p50", "")), ("http_ttfb_p99_ms", r.get("ttft_p99", "")),
        ]))
    out.sort(key=lambda x: (PROMPTS.get(x["prompt"], 9), x["arm"], ival(x["rep"]) or 0))
    return out


def summarize(runs):
    groups = OrderedDict()
    for r in runs:
        groups.setdefault((r["prompt"], r["arm"]), []).append(r)
    out = []
    for (prompt, arm), rs in groups.items():
        tot = lambda k: sum(ival(x[k]) or 0 for x in rs) if all(ival(x[k]) is not None for x in rs) else ""
        out.append(OrderedDict([("prompt", prompt), ("arm", arm), ("n_runs", len(rs)),
                                ("offered_rps", ",".join(sorted({str(x["offered_rps"]) for x in rs}))),
                                ("main_s", ",".join(sorted({str(x["main_s"]) for x in rs}))),
                                ("attempts", tot("attempts")), ("validated_completions", tot("validated_completions")),
                                ("failures", tot("failures")), ("indeterminate", tot("indeterminate")),
                                ("interrupted", tot("interrupted"))]))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-csv", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    runs = build(list(csv.DictReader(open(a.runs_csv))))
    if not runs:
        print("no live runs in", a.runs_csv)
        return 0
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(runs[0]))
        w.writeheader()
        w.writerows(runs)
    summ = summarize(runs)
    sp = a.out.with_name(a.out.stem + ".summary.csv")
    with open(sp, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(summ[0]))
        w.writeheader()
        w.writerows(summ)
    print(f"live probe: {len(runs)} run(s) -> {a.out} ; per prompt and arm -> {sp}")
    print("http_ttfb_* = k6 HTTP time to first byte of validated successes, a proxy for TTFT (not the model's TTFT)")
    print(f"{'prompt':7s} {'arm':13s} {'n':>2s} {'rps':>4s} {'main_s':>6s} {'attempts':>8s} {'validated':>9s} {'failures':>8s}")
    for s in summ:
        print(f"{s['prompt']:7s} {s['arm']:13s} {s['n_runs']:>2d} {s['offered_rps']:>4s} {s['main_s']:>6s} "
              f"{str(s['attempts']):>8s} {str(s['validated_completions']):>9s} {str(s['failures']):>8s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
