"""Compare two Tweebyte implementation changes against their common frozen application revision."""
import argparse
from collections import defaultdict
import csv
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import subprocess

from catalog import ROOT

COMMIT = re.compile("[0-9a-f]{40}")
ACTIVITY_COLUMNS = ("id", "arm", "actor", "kind", "activity", "started_at", "ended_at")


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def difference(base, revision, scope):
    if not COMMIT.fullmatch(base) or not COMMIT.fullmatch(revision) or base == revision:
        raise ValueError("supply distinct full Tweebyte implementation commit IDs")
    git("merge-base", "--is-ancestor", base, revision)
    args = ("--no-ext-diff", "--no-textconv", "--no-renames", base, revision, "--", *scope)
    patch = git("--literal-pathspecs", "diff", "--binary", *args)
    stats = git("--literal-pathspecs", "diff", "--numstat", "-z", *args)
    changes = []
    for raw in stats.split(b"\0"):
        if raw:
            added, removed, name = raw.decode().split("\t", 2)
            changes.append({"file": name, "added": int(added) if added != "-" else None,
                            "removed": int(removed) if removed != "-" else None})
    if not changes:
        raise ValueError("no changes to scoped application files")
    return {"commit": revision, "changes": changes, "patch_sha256": sha256(patch).hexdigest()}, patch


def timestamp(text):
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("activity timestamps require an explicit UTC offset")
    return value.astimezone(timezone.utc)


def activities(data):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    if reader.fieldnames != list(ACTIVITY_COLUMNS):
        raise ValueError("activity CSV columns must be " + ",".join(ACTIVITY_COLUMNS))
    ids, kinds, workers, totals = set(), {}, defaultdict(list), {}
    for row in reader:
        if None in row or not all(row[key] and row[key].strip() for key in ACTIVITY_COLUMNS):
            raise ValueError(f"activity row {reader.line_num} has a missing or extra field")
        key, arm, actor, kind, _, start, end = (row[k].strip() for k in ACTIVITY_COLUMNS)
        if key in ids or arm not in ("adapter", "direct", "shared") or kind not in ("human", "tool"):
            raise ValueError(f"activity {key} has a duplicate ID or unknown arm or actor kind")
        start, end = timestamp(start), timestamp(end)
        if end <= start or kinds.setdefault(actor, kind) != kind:
            raise ValueError(f"activity {key} has a nonpositive interval or inconsistent actor kind")
        ids.add(key)
        workers[actor].append((start, end, key))
        delta = end - start
        micros = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
        bucket = totals.setdefault(arm, {})
        bucket[kind] = bucket.get(kind, 0) + micros
    if not ids:
        raise ValueError("the supplied activity log is empty")
    for actor, intervals in workers.items():
        intervals.sort()
        for previous, current in zip(intervals, intervals[1:]):
            if previous[1] > current[0]:
                raise ValueError(f"{actor} has overlapping activities {previous[2]} and {current[2]}")
    return {"source_sha256": sha256(data).hexdigest(), "entries": len(ids),
            "recorded_seconds": {arm: {kind: micros / 1_000_000 for kind, micros in group.items()}
                                 for arm, group in totals.items()}}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "adapter", "direct"):
        cli.add_argument("--" + name, required=True)
    cli.add_argument("--scope", required=True, nargs="+", help="same service or feature paths for both changes")
    cli.add_argument("--activity-log", type=Path, help="recorded active work intervals for this scoped migration")
    cli.add_argument("--out", type=Path, required=True)
    a = cli.parse_args()
    if a.adapter == a.direct:
        cli.error("supply the distinct adapter and direct implementations")
    for path in a.scope:
        if Path(path).is_absolute() or ".." in Path(path).parts or path.startswith(":"):
            cli.error("use literal repository-relative paths")
    try:
        rows = {arm: difference(a.base, revision, a.scope) for arm, revision in (("adapter", a.adapter), ("direct", a.direct))}
        data = a.activity_log.read_bytes() if a.activity_log else None
        activity = activities(data) if data is not None else None
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        cli.error(str(err))
    a.out.mkdir(parents=True, exist_ok=False)
    report = {"base": a.base, "scope": a.scope, "activity": activity}
    if data is not None:
        (a.out / "activity.csv").write_bytes(data)
    for arm, (summary, patch) in rows.items():
        report[arm] = summary
        (a.out / (arm + ".patch")).write_bytes(patch)
    (a.out / "effort.json").write_text(json.dumps(report, indent=2) + "\n")
