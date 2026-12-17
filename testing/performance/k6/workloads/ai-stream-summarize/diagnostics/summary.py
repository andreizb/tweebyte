"""Recompute the streaming diagnostics from derived counters. No service or network access."""

import csv
from math import isclose
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent


def read(name, folder=HERE / "data"):
    with (folder / f"{name}.csv").open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def check(ok, label):
    if not ok:
        raise ValueError(f"Inconsistent input for {label}")


def select(rows, **filters):
    return [r for r in rows if all(r[k] == str(v) for k, v in filters.items())]


def client(r):
    return int(r["validated_main"]) / 180


def residency(r):
    return float(r["res_sum_s"]) / int(r["res_n"])


def occupancy(r, pool):
    return float(r["busy_s"]) / float(r["span_s"]) / pool


def applications():
    rows = read("application")
    check(len(rows) == len({r["id"] for r in rows}) == 26, "application rows")
    for r in rows:
        scheduled, launched = int(r["nominal_scheduled"]), int(r["launched"])
        check(scheduled == 180 * int(r["rate"]) and launched in (scheduled, scheduled + 1), r["id"])
        check(int(r["k6_dropped_all"]) == int(r["interrupted"]) == 0, r["id"])
        outcomes = ("validated_main", "validated_drain", "main_http_5xx", "transport")
        check(launched == sum(int(r[k]) for k in outcomes), r["id"])
        gate = int(r["transport_for_gate"])
        passed = gate <= 50 and gate <= 0.005 * launched
        check(r["status"] == ("valid" if passed else "invalid"), r["id"])
        if not passed:
            print(f'Excluded {r["id"]}: {gate} gated failures, {r["transport"]} total transport')
    check({r["id"] for r in rows if r["status"] == "invalid"} == {"P1", "P4"}, "exclusions")
    return select(rows, status="valid")


def pools(rows):
    for workload, rate, count in [("W1", 200, 2), ("W2", 250, 3)]:
        group = select(rows, study="pool", workload=workload, rate=rate)
        diffs = []
        for block in range(1, count + 1):
            pair = select(group, block=block)
            order = ["400", "800"] if block % 2 else ["800", "400"]
            check([r["pool"] for r in pair] == order, (workload, block))
            lo, hi = sorted(pair, key=lambda r: int(r["pool"]))
            diffs.append(client(hi) - client(lo))
        sides = [select(group, pool=n) for n in (400, 800)]
        a, b = [mean(map(client, side)) for side in sides]
        s, t = [mean(map(residency, side)) for side in sides]
        print(f"{workload}/{rate} 400 -> 800: {a:.2f} -> {b:.2f}/s ({100*(b/a-1):+.1f}%), "
              f"residency {s:.3f} -> {t:.3f} s, paired delta/s", *(f"{v:+.2f}" for v in diffs))
    for gen in ("local", "remote"):
        group = select(rows, study="placement", generator=gen, pool=800)
        check(len(group) == 2, gen)
        server = mean(float(r["server_completed"]) / float(r["span_s"]) for r in group)
        print(f'W1 placement, 800 {gen}: server {server:.2f}/s, '
              f'transport {sum(int(r["transport"]) for r in group)}')


def sustained(r, minutes):
    windows = select(minutes, id=r["id"])
    check([w["minute"] for w in windows] == ["2", "3"], r["id"])
    for w in windows:
        rejected = all(float(w[k]) > 0 for k in ("pool_rejections", "server_rejected"))
        pressure = float(w["queued10_pct"]) >= 80 or (rejected and int(r["main_http_5xx"]) > 0)
        if float(w["span_s"]) < 56 or occupancy(w, 400) < 0.95 or not pressure:
            return False
    return (float(r["span_s"]) >= 175 and occupancy(r, 400) >= 0.95
            and int(r["transport"]) <= 0.001 * int(r["launched"]))


def capacity(label, low, high, observed):
    extrapolated = 400 / low
    print(f"{label} residency {low:.3f} -> {high:.3f} s, low-load estimate {extrapolated:.2f}/s, "
          f"observed {observed:.2f}/s ({100*(extrapolated/observed-1):+.1f}% excess), "
          f"retrospective {400/high:.2f}/s")


def loads(rows):
    primary = select(read("selected-runs", HERE.parent / "replay/data"), workload="W2",
                     arm="async-pinned", pool=400, tokens_per_response=150,
                     backend="mock", transport="sse", inclusion="measured")
    grid = [r for r in primary if r["group"] in ("primary", "transition")]
    ref = select(grid, rps=125)
    points = [select(grid, rps=rate) for rate in (140, 145)]
    check(all(len(x) == 5 for x in [ref, *points]), "primary W2")
    capacity("Primary W2", mean(float(r["residency_mean_s"]) for r in ref),
             mean(float(r["residency_mean_s"]) for p in points for r in p),
             mean(mean(float(r["success_completion_rps"]) for r in p) for p in points))

    load = select(rows, study="load", workload="W2", pool=400)
    windows = read("saturation")
    sat = [r for r in load if sustained(r, windows)]
    check([r["id"] for r in sat] == ["F5", "F6", "F7", "F9"], "saturation")
    print("Saturated W2 attempts:", *(r["id"] for r in sat))
    op = select(sat, rate=min(int(r["rate"]) for r in sat))
    low, = select(load, rate=125)
    check(len(op) == 2 and all(r["rate"] == "150" for r in op), "operating point")
    capacity("Separate W2", residency(low), mean(map(residency, op)), mean(map(client, op)))

    cohorts = read("cohorts")
    check(len(cohorts) == 3, "complete cohorts")
    for r in [low, *op]:
        c, = select(cohorts, id=r["id"])
        n = int(c["n"])
        check(n == int(r["validated_main"]) + int(r["validated_drain"]), r["id"])
        check([int(c[k]) for k in ("join_n", "send_n", "itl_n")] == [n, 151*n, 149*n], r["id"])
    for metric in ("res", "join", "send", "itl"):
        ms = {c["id"]: 1000 * float(c[f"{metric}_sum_s"]) / int(c["n"]) for c in cohorts}
        a, b = ms[low["id"]], mean(ms[r["id"]] for r in op)
        print(f"W2 through drain, {metric} ms/stream: {a:.3f} -> {b:.3f} ({b-a:+.3f})")


def delivery(rows):
    for s in read("samples"):
        r, = select(rows, study="delivery", id=s["id"])
        check(int(s["tokens"]) == 150 * int(s["complete"]), r["id"])
        print(f'W1 {r["pool"]} {r["delivery"]}: {client(r):.2f}/s, n={s["complete"]}, '
              f'requested {float(s["requested"]):.2f} ms, late {float(s["late"])/1000:.3f} s, '
              f'overlap with earlier submissions {float(s["late_submit"]):.2f} ms, '
              f'cohort submit waits >=10 ms {s["timerSubmit_n"]}')


def standalone():
    pilot, trials = read("pilot"), read("standalone")
    for study in (pilot, trials):
        check(len(study) == 12, "JVM count")
        for r in study:
            n = int(r["streams"])
            check(r["valid"] == "True" and int(r["budget_ms"]) == 1909 and
                  n == 4 * int(r["slots"]) and int(r["tokens"]) == n * 150, r["order"])
    for slots in (400, 800):
        values = [mean(float(r["duration_ms"]) for r in select(pilot, slots=slots, arm=arm))
                  for arm in ("stock", "inline", "reactor")]
        print(f"Pilot {slots}, Spring stock / inline and Reactor bounded, ms:",
              *(f"{v:.2f}" for v in values))
    for r in trials:
        phases = ("budget_ms", "setup_ms", "late_ms", "rearm_ms", "tail_ms")
        check(r["slots"] == "800" and r["loss"] == r["truncated"] == "0", r["order"])
        check(isclose(float(r["duration_ms"]), sum(float(r[k]) for k in phases)), r["order"])
    for family in ("R368", "R376", "AI101"):
        arms = [select(trials, family=family, delivery=d) for d in ("bounded", "inline")]
        check(all([r["block"] for r in arm] == ["1", "2"] for arm in arms), family)
        a, b = [mean(float(r["duration_ms"]) for r in arm) / 1000 for arm in arms]
        u, v = [mean(int(r["submit10_n"]) / float(r["span_s"]) for r in arm) for arm in arms]
        print(f"{family} 800: {a:.3f} -> {b:.3f} s ({100*(b/a-1):+.1f}%), "
              f"submit waits >=10 ms/s {u:.1f} -> {v:.1f}")


if __name__ == "__main__":
    valid = applications()
    pools(valid)
    loads(valid)
    delivery(valid)
    standalone()
