"""Export one row per physical execution, retaining phase, pairing, errors and raw evidence identities."""
import argparse
import csv
import json
import math
from pathlib import Path
from uuid import UUID

from register import file_sha


def quantiles(values):
    ordered = sorted(values)
    if not ordered:
        return {"p50_ms": None, "p95_ms": None, "p99_ms": None}
    def percentile(q):
        rank = (len(ordered) - 1) * q
        low = int(rank)
        return ordered[low] + (ordered[math.ceil(rank)] - ordered[low]) * (rank - low)
    return {f"p{q}_ms": percentile(q / 100) for q in (50, 95, 99)}


def physical_rows(paths):
    rows = []
    seen = set()
    signatures = {}
    positions = set()
    for path in paths:
        result = json.loads(path.read_text())
        if result["schema"] != "tweebyte.physical-trial.v1":
            raise ValueError(f"{path} has an unknown physical trial format")
        if result["evidence_origin"] not in ("generator-output", "synthetic-control"):
            raise ValueError(f"{path} lacks a recognized evidence origin")
        observed = result["observation"]
        row = dict(result["identity"])
        row.setdefault("postgresql_replication_ack", "")
        row["evidence_origin"] = result["evidence_origin"]
        if row["evidence_origin"] == "synthetic-control":
            if row["phase"] != "functional" or result["verification"] != "synthetic-only":
                raise ValueError("synthetic controls require a functional phase and synthetic-only verification")
        elif result["verification"] not in ("passed", "failed"):
            raise ValueError("generator output requires a recorded verification outcome")
        physical = row["physical_trial_id"]
        if str(UUID(physical)) != physical or physical in seen:
            raise ValueError(f"duplicate or missing physical execution identity at {path}")
        seen.add(physical)
        pair = (row["phase"], row["site"], row["block_id"], row["pair_id"])
        position = (*pair, row["order_in_pair"])
        if position in positions:
            raise ValueError(f"duplicate execution position in paired block {pair}")
        positions.add(position)
        signature = (row["workload"], row["offered_schedule_sha256"], row["logical_fixture_sha256"], row["aggregate_budget_sha256"])
        if signatures.setdefault(pair, signature) != signature:
            raise ValueError(f"paired workloads, schedules or fixture inputs differ in {pair}")
        for field in ("offered", "started", "commits", "conflicts", "other", "dropped", "missing_samples"):
            row[field] = observed[field]
        for field in ("reads", "http_errors", "wrong_bodies", "unmatched"):
            row[field] = observed.get(field)
        for label, stats in observed["request_latency_ms"].items():
            row.update({label + "_" + key: value for key, value in stats.items()})
        row.update(verification=result["verification"], raw_sha256=result["raw_sha256"],
                   admission_sha256=result["admission_sha256"], receipt_sha256=file_sha(path))
        row.update(generator_exit=result.get("generator_exit"), attempts_sha256=result.get("attempts_sha256"),
                   expected_sha256=result.get("expected_sha256"), trial_sha256=result.get("trial_sha256"),
                   status_counts=json.dumps(observed.get("status_counts", {}), sort_keys=True),
                   errors=json.dumps(result.get("errors", [])))
        rows.append(row)
    if not rows:
        raise ValueError("supply at least one physical trial")
    by_id = {r["physical_trial_id"]: r for r in rows}
    for r in rows:
        if r["retry_of"]:
            previous = by_id.get(r["retry_of"])
            match = ("phase", "site", "block_id", "pair_id", "condition_id", "offered_schedule_sha256", "logical_fixture_sha256",
                     "postgresql_replication_ack")
            if previous is None or any(previous[k] != r[k] for k in match) or previous["order_in_pair"] >= r["order_in_pair"]:
                raise ValueError("retry has no matching earlier physical execution")
    return sorted(rows, key=lambda r: (r["phase"], r["site"], r["block_id"], r["pair_id"], r["order_in_pair"]))


def export(paths, dest):
    rows = physical_rows(paths)
    with dest.open("x", newline="") as out:
        columns = list(dict.fromkeys(key for row in rows for key in row))
        writer = csv.DictWriter(out, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--receipt", required=True, nargs="+", type=Path)
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    try:
        export(args.receipt, args.out)
    except (OSError, KeyError, TypeError, ValueError) as err:
        cli.exit(2, f"{err}\n")
