#!/usr/bin/env python3
"""Generate AI stream-executor attribution figures from per-run Prometheus samples.

Reads each run's <c>_<i>_prom.csv (in-run Prometheus time-series) anywhere under --results-root and writes:

1. attribution-summary.csv: one row per run. The label carries the full cell configuration (arm, workload, transport,
   pool, rate, output tokens, prompt, backend, calibration, campaign), so the output-length and prompt-length probe
   cells never share a label. Every aggregate is taken over the MAIN window only: the scrape-aligned span from the
   first scrape at or after the main-window start to the last scrape at or before its end (the same rule as the Java
   analysis), read from the run's raw outcome log header. Columns:
     pool_active_max, queue_depth_max   largest sampled value inside the span
     rejections_total_delta             AbortPolicy rejections inside the span
     executor_tasks_delta_diag          EXECUTOR TASKS, a diagnostic only (one handoff stream runs many tasks), never a
                                        stream count or throughput
     occupied_workers_mean              delta(tweebyte_pool_worker_busy_seconds_total) / span seconds
     reactive_in_flight_max             WebFlux in-flight gauge maximum inside the span
   A run without a main-window header (legacy layout) has window=unavailable and EMPTY aggregates, never whole-run
   numbers. A counter that decreases inside the span (restart) is EMPTY too. A series the scrape did not contain is
   EMPTY, never 0.

2. attribution_<label>_run<i>.png: the whole run's time series for the selected rate(s) (pool_active, queue_depth,
   cumulative rejections and, for MVC when emitted, occupied workers from busy seconds; for WebFlux in-flight and
   completed streams), with the main window shaded.

Campaign layouts are discovered recursively and attempts whose provenance.json is not status=ok are skipped (their
evidence stays on disk; it is simply not plotted).

  python3 gen-attribution-figures.py [--results-root DIR] [--out-dir DIR] [--summary-out CSV] [--rps 500 [--rps 650 ...]]
Defaults are repo-relative: <repo>/testing-results/performance/k6, .../figures, .../attribution-summary.csv.
"""
import argparse
import csv
import gzip
import json
import math
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[6]
NAN = float("nan")

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    HAVE_MPL = True
except Exception:
    HAVE_MPL = False
    print("matplotlib not available — will only write the summary CSV")


def num(v):
    if v is None or v == "":
        return NAN
    try:
        return float(v)
    except ValueError:
        return NAN


def parse_prom_csv(path):
    rows = []
    with open(path) as f:
        for r in csv.DictReader(f):
            try:
                rows.append({
                    "t": int(r["t_secs"]),
                    "ts_ms": num(r.get("ts_ms")),
                    "pool_active": num(r.get("pool_active")),
                    "queue_depth": num(r.get("queue_depth")),
                    "tasks": num(r.get("tasks_completed")),
                    "rejections_total": num(r.get("rejections_total")),
                    "busy_s": num(r.get("worker_busy_s")),
                    "reactive_in_flight": num(r.get("reactive_in_flight")),
                    "reactive_completed": num(r.get("reactive_completed")),
                })
            except (KeyError, ValueError):
                continue
    return rows


def run_summary(run_txt):
    """The k6 summary JSON embedded in the run .txt (None when absent)."""
    text = Path(run_txt).read_text()
    dec = json.JSONDecoder()
    pos = text.find("{")
    while pos >= 0:
        try:
            obj, _ = dec.raw_decode(text[pos:])
            if isinstance(obj, dict) and "workload" in obj:
                return obj
        except ValueError:
            pass
        pos = text.find("{", pos + 1)
    return None


def main_window(run_txt):
    """(start_ms, end_ms) of the main window from the sibling raw outcome log's first main header, or None."""
    stem = str(run_txt)[:-len(".txt")]
    for ext, opener in (("_outcomes.jsonl.gz", gzip.open), ("_outcomes.jsonl", open)):
        p = Path(stem + ext)
        if not p.exists():
            continue
        try:
            with opener(p, "rt") as fh:
                for line in fh:
                    if not line.startswith("{") or ('"k":"w"' not in line and '"k": "w"' not in line):
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if rec.get("sc") == "m" and rec.get("t0") is not None and rec.get("dur_ms") is not None:
                        return int(rec["t0"]), int(rec["t0"]) + int(rec["dur_ms"])
        except (OSError, ValueError, EOFError):
            return None
    return None


def arm_of(summary):
    if summary.get("stack") == "async":
        return "async-handoff" if summary.get("dispatch_mode") == "handoff" else "async-pinned"
    return summary.get("stack", "")


def label_of(summary):
    """Arm + the cell configuration of the Java cell key (transport, pool, rate, tokens, prompt, backend, calibration,
    campaign), so different probe configurations never share a label."""
    parts = [arm_of(summary), summary.get("workload", ""), summary.get("transport") or "sse",
             f"p{summary.get('pool_size') or '-'}", f"rps{summary.get('target_rps', '-')}",
             f"k{summary.get('tokens_per_response', '-')}", summary.get("prompt_variant") or "canonical",
             summary.get("ai_backend") or "mock", summary.get("calibration_tag") or "-", summary.get("campaign") or "-"]
    return "_".join(str(p) for p in parts).replace("/", "-")


def attempt_ok(prom_csv, root):
    for p in prom_csv.parents:
        prov = p / "provenance.json"
        if prov.exists():
            try:
                return json.loads(prov.read_text()).get("status") == "ok"
            except ValueError:
                return False
        if p == root:
            break
    return True   # legacy layout: no provenance


def occupied_workers(rows):
    """Per-sample mean occupied workers from the busy-seconds counter (for the time-series plot); NaN where unknown."""
    out = [NAN]
    for a, b in zip(rows, rows[1:]):
        dt = (b["ts_ms"] - a["ts_ms"]) / 1000.0
        d = b["busy_s"] - a["busy_s"]
        out.append(d / dt if dt > 0 and not math.isnan(d) and d >= 0 else NAN)
    return out


def finite(xs):
    return [x for x in xs if not math.isnan(x)]


def good(r):
    """A scrape row with a timestamp and at least one metric value (a failed scrape is all blank)."""
    return not math.isnan(r["ts_ms"]) and any(not math.isnan(r[k]) for k in r if k not in ("t", "ts_ms"))


def span(rows, window):
    """Rows of the scrape-aligned main span: first good scrape at/after the start .. last at/before the end."""
    if window is None:
        return None
    t0, t1 = window
    idx = [i for i, r in enumerate(rows) if good(r)]
    i0 = next((i for i in idx if rows[i]["ts_ms"] >= t0), None)
    i1 = next((i for i in reversed(idx) if rows[i]["ts_ms"] <= t1), None)
    if i0 is None or i1 is None or i1 <= i0:
        return None
    return rows[i0:i1 + 1]


def delta(sp, key):
    """Counter delta over the span; NaN when an endpoint is blank or the counter decreased inside the span."""
    if not sp or math.isnan(sp[0][key]) or math.isnan(sp[-1][key]):
        return NAN
    v = finite([r[key] for r in sp])
    if any(b < a for a, b in zip(v, v[1:])):
        return NAN
    return sp[-1][key] - sp[0][key]


def mx(xs):
    f = finite(xs)
    return max(f) if f else NAN


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results-root", type=Path, default=REPO / "testing-results/performance/k6")
    ap.add_argument("--out-dir", type=Path, default=REPO / "testing-results/figures")
    ap.add_argument("--summary-out", type=Path, default=REPO / "testing-results/attribution-summary.csv")
    ap.add_argument("--rps", type=int, action="append", help="rates to plot (repeatable); default 500, the legacy cliff cell")
    args = ap.parse_args(argv)
    plot_rps = {str(r) for r in (args.rps or [500])}

    summary_rows, cell_runs = [], {}
    for prom_csv in sorted(args.results_root.rglob("*_prom.csv")):
        stem = prom_csv.name[:-len("_prom.csv")]
        run_txt = prom_csv.with_name(stem + ".txt")
        if not run_txt.exists() or not attempt_ok(prom_csv, args.results_root):
            continue
        summ = run_summary(run_txt)
        rows = parse_prom_csv(prom_csv)
        if not summ or not rows:
            continue
        label = label_of(summ)
        try:
            run_idx = int(stem.split("_")[1])
        except (IndexError, ValueError):
            run_idx = 0
        window = main_window(run_txt)
        sp = span(rows, window)
        occ = occupied_workers(rows) if not math.isnan(rows[0]["ts_ms"]) else [NAN] * len(rows)
        span_s = (sp[-1]["ts_ms"] - sp[0]["ts_ms"]) / 1000.0 if sp else NAN
        busy = delta(sp, "busy_s")
        summary_rows.append({
            "label": label, "arm": arm_of(summ), "run_id": summ.get("run_id", ""), "run_idx": run_idx,
            "window": "main" if sp else "unavailable",
            "window_start_ms": int(sp[0]["ts_ms"]) if sp else "", "window_end_ms": int(sp[-1]["ts_ms"]) if sp else "",
            "window_s": span_s,
            "pool_active_max": mx([r["pool_active"] for r in sp]) if sp else NAN,
            "queue_depth_max": mx([r["queue_depth"] for r in sp]) if sp else NAN,
            "executor_tasks_delta_diag": delta(sp, "tasks"),
            "rejections_total_delta": delta(sp, "rejections_total"),
            "occupied_workers_mean": busy / span_s if sp and span_s > 0 and not math.isnan(busy) else NAN,
            "reactive_in_flight_max": mx([r["reactive_in_flight"] for r in sp]) if sp else NAN,
            "prom_file": str(prom_csv), "rps": str(summ.get("target_rps")),
        })
        cell_runs.setdefault(label, []).append((run_idx, rows, occ, summ, window))

    if not summary_rows:
        print("no per-cell prom.csv files found; nothing to generate")
        return 0
    args.summary_out.parent.mkdir(parents=True, exist_ok=True)
    fields = [k for k in summary_rows[0] if k != "rps"]
    with open(args.summary_out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in summary_rows:
            w.writerow({k: ("" if isinstance(v, float) and math.isnan(v) else v) for k, v in r.items()})
    print(f"wrote {args.summary_out} with {len(summary_rows)} rows across {len(cell_runs)} cells "
          f"({len({r['arm'] for r in summary_rows})} arms; {sum(r['window'] == 'main' for r in summary_rows)} main-window rows)")
    if not HAVE_MPL:
        return 0

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for label, runs_list in sorted(cell_runs.items()):
        run_idx, rows, occ, summ, window = sorted(runs_list, key=lambda x: x[0])[0]
        if str(summ.get("target_rps")) not in plot_rps:
            continue
        ts = [r["t"] for r in rows]
        fig, ax1 = plt.subplots(figsize=(10, 5))
        ax1.set_xlabel("Time since the poller started (s)")
        if window is not None and not math.isnan(rows[0]["ts_ms"]):
            # map epoch-ms window onto the t_secs axis via the first row's (t, ts_ms) pair
            off = rows[0]["ts_ms"] / 1000.0 - rows[0]["t"]
            ax1.axvspan(window[0] / 1000.0 - off, window[1] / 1000.0 - off, color="0.92", label="main window")
        if summ.get("stack") == "async":
            ax1.set_ylabel("workers / queue")
            lines = ax1.plot(ts, [r["pool_active"] for r in rows], label="pool_active (sampled)", color="tab:blue")
            lines += ax1.plot(ts, [r["queue_depth"] for r in rows], label="queue_depth", color="tab:orange")
            if finite(occ):
                lines += ax1.plot(ts, occ, label="occupied workers (Δ busy s / Δt)", color="tab:green")
            ax2 = ax1.twinx()
            ax2.set_ylabel("cumulative rejections (Δ)", color="tab:red")
            base = next((r["rejections_total"] for r in rows if not math.isnan(r["rejections_total"])), NAN)
            lines += ax2.plot(ts, [r["rejections_total"] - base for r in rows], label="rejections_total Δ", color="tab:red", linestyle="--")
            ax2.tick_params(axis="y", labelcolor="tab:red")
        else:
            ax1.set_ylabel("reactive_in_flight")
            lines = ax1.plot(ts, [r["reactive_in_flight"] for r in rows], label="reactive_in_flight", color="tab:blue")
            ax2 = ax1.twinx()
            ax2.set_ylabel("cumulative completed (Δ)", color="tab:green")
            base = next((r["reactive_completed"] for r in rows if not math.isnan(r["reactive_completed"])), NAN)
            lines += ax2.plot(ts, [r["reactive_completed"] - base for r in rows], label="completed Δ", color="tab:green", linestyle="--")
            ax2.tick_params(axis="y", labelcolor="tab:green")
        handles = lines + [h for h in ax1.get_legend_handles_labels()[0] if h.get_label() == "main window"]
        ax1.legend(handles, [h.get_label() for h in handles], loc="upper left")
        plt.title(f"Attribution time-series — {label} (run {run_idx})", fontsize=9)
        plt.tight_layout()
        out = args.out_dir / f"attribution_{label}_run{run_idx}.png"
        plt.savefig(out, dpi=150)
        plt.close()
        print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
