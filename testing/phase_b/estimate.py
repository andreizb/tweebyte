"""Estimate sequential local duration from an explicit run list and matched, authorized local pilots."""
import argparse
import csv
from decimal import Decimal
from pathlib import Path


def estimate(schedule, pilots):
    samples = {}
    for row in pilots:
        key = row["case_id"]
        duration = Decimal(row["wall_seconds"])
        if not duration.is_finite() or duration <= 0:
            raise ValueError("pilot must contain a positive end-to-end duration")
        samples.setdefault(key, []).append(duration)
    seconds, count, missing = Decimal(0), 0, []
    used = set()
    for row in schedule:
        key, repeats = row["case_id"], int(row["trials"])
        if key in used or repeats < 1:
            raise ValueError(f"duplicate case or invalid trial count at {key}")
        used.add(key)
        count += repeats
        if key not in samples:
            missing.append(key)
            continue
        seconds += repeats * sum(samples[key]) / len(samples[key])
    if not count or missing:
        raise ValueError(f"{count} scheduled trials; missing matched pilot cases: {', '.join(missing) or 'empty plan'}")
    return count, seconds


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--schedule", type=Path, required=True, help="CSV with case_id,trials")
    cli.add_argument("--pilots", type=Path, required=True, help="CSV with case_id,wall_seconds including reset and verification")
    args = cli.parse_args()
    with args.schedule.open() as plan, args.pilots.open() as observations:
        trials, duration = estimate(csv.DictReader(plan), csv.DictReader(observations))
    print(f"{trials} trials, {duration / 3600:.2f} estimated local hours")
