#!/usr/bin/env python3
"""Fail-closed environmental sentinels for the native macOS benchmark, not an H1 filter."""
import csv
import math
from pathlib import Path
import subprocess
import sys
import tempfile


def exactly_one(paths):
    found = list(paths)
    if len(found) != 1:
        raise ValueError(f"expected exactly one artifact, got {len(found)}")
    return found[0]


def check(attempt, analysis, run_id, status):
    validation = exactly_one(attempt.glob("results_*/*_validation.txt"))
    fields = dict(line.split("=", 1) for line in validation.read_text().splitlines() if "=" in line)
    if status != "ok" or fields.get("cell_status") != "OK":
        raise ValueError(f"runner={status}, cell={fields.get('cell_status')}, "
                         f"request_timeouts={fields.get('request_timeout_count', 'unavailable')}")
    if not all(fields.get(k) == "0" for k in ("request_timeout_count", "dial_timeout_count", "main_errors")):
        raise ValueError("nonzero or unavailable timeout/error count")
    jar = analysis / "target" / "analysis-0.0.1-SNAPSHOT.jar"
    with tempfile.TemporaryDirectory(prefix="tweebyte-checkpoint-") as tmp:
        report = Path(tmp) / "run.csv"
        subprocess.run(["java", "-jar", str(jar), "ingest", "--results-root", str(attempt),
                        "--out", str(report), "--campaign-manifest", str(analysis / "campaign-manifest.tsv")],
                       check=True, stdout=subprocess.DEVNULL, timeout=60)
        with report.open(newline="") as stream:
            row = exactly_one(csv.DictReader(stream))
    if row["run_id"] != run_id or row["residency_status"] != "ok":
        raise ValueError("checkpoint evidence does not match the run or residency is unavailable")
    residence = float(row["residency_mean_s"])
    count = float(row["residency_count"])
    rejects = float(row["reject_delta_main"])
    if not (math.isfinite(residence) and 0 < residence <= 3 and math.isfinite(count) and count > 0
            and rejects == 0 and float(row["dropped"]) == 0):
        raise ValueError(f"mean residency={residence}s (limit 3s), samples={count}, main rejects={rejects}, dropped={row['dropped']}")
    return f"mean residency={residence:.3f}s, main rejects=0, timeouts=0, dropped=0"


if __name__ == "__main__":
    try:
        print(check(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
