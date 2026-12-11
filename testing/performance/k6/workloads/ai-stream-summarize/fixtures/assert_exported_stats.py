#!/usr/bin/env python3
"""Assert, from the EXPORTED CSVs only, that a truncated HTTP 200 never reaches success statistics.

Reads runs.csv / cells.csv produced by `analysis ingest` + `analysis report` (this is a check on
their output, not an ingest). Expects the two-case pilot: rep 1 = valid W2 stream, rep 2 = truncated 200.
"""
import csv
import sys
from pathlib import Path

d = Path(sys.argv[1])
runs = list(csv.DictReader(open(d / "runs.csv")))
cells = list(csv.DictReader(open(d / "cells.csv")))
fail = []


def check(name, cond, detail=""):
    print(("ok   - " if cond else "FAIL - ") + name + (f"   [{detail}]" if not cond and detail else ""))
    if not cond:
        fail.append(name)


by_rep = {r["rep"]: r for r in runs}
valid, bad = by_rep["1"], by_rep["2"]
print()
print(f"{'run':8s} {'attempted':>9s} {'success':>8s} {'incomplete':>10s} {'success_count':>13s} {'success_p99_ms':>14s} {'err_incomplete':>14s}")
for name, r in (("valid", valid), ("truncated", bad)):
    print(f"{name:8s} {r['attempted_main']:>9s} {r['out_success']:>8s} {r['out_incomplete']:>10s} {r['success_count']:>13s} {r['success_p99']:>14s} {r['err_incomplete']:>14s}")
print()
check("valid stream: every attempt is a validated success", valid["out_success"] == valid["attempted_main"] != "0" and valid["out_incomplete"] == "0")
check("valid stream: success statistics exported (count > 0, p99 present)", int(valid["success_count"]) > 0 and valid["success_p99"] != "")
check("truncated 200: ZERO validated successes", bad["out_success"] == "0" and bad["success_count"] == "0")
check("truncated 200: no success p99/mean/max exported", bad["success_p99"] == "" and bad["success_mean"] == "" and bad["success_max"] == "")
check("truncated 200: counted as incomplete, preserved as an error", int(bad["out_incomplete"]) > 0 and bad["err_incomplete"] == bad["out_incomplete"] and int(bad["errors"]) > 0)
check("truncated 200: kept out of the transport-error class", bad["err_eof"] == "0" and bad["err_conn_reset"] == "0")
check("truncated 200: no steady-state success completions", bad["success_completion_rps"] == "0.000")
cell = cells[0]
check("one shared cell holds both runs", len(cells) == 1, len(cells))
check("cell pooled success population == valid stream only", cell["pooled_n"] == valid["success_count"], (cell["pooled_n"], valid["success_count"]))
check("cell counts the truncated 200s as incomplete", cell["incomplete_total"] == bad["out_incomplete"], cell["incomplete_total"])
check("all-failed run is quarantined, not contributing", cell["n_runs"] == "1" and cell["quarantined_n_runs"] == "1")
check("pooled success p99 equals the valid run's p99 (nothing else pooled)", abs(float(cell["pooled_p99"]) - float(valid["success_p99"])) < 1e-6)
print(f"---- {len(fail)} failure(s)")
sys.exit(1 if fail else 0)
