"""Render audited Figure-source CSV; never select or synthesize measurements."""
import argparse
import csv
from collections import defaultdict
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import NullLocator, NullFormatter, FuncFormatter

ARMS = {
    "async-pinned": ("MVC pinned", "#b6372b", "o"),
    "async-handoff": ("MVC handoff", "#00816a", "s"),
    "reactive": ("WebFlux", "#295f9e", "^"),
}
TITLES = {"W0": "Paced stream", "W1": "Chat stream", "W2": "Chat with tool call"}
OVERVIEW_TICKS = [10, 25, 50, 75, 100, 150, 200, 250, 300, 350, 400, 500, 650]
DETAILS = {
    "W0": ((185, 235), [190, 200, 205, 210, 215, 220, 225, 230]),
    "W1": ((185, 230), [190, 195, 200, 205, 210, 215, 225]),
    "W2": ((115, 160), [120, 125, 130, 135, 140, 145, 150, 155]),
}
YLOG = [2, 5, 10, 20, 40, 60]
plt.rcParams.update({"font.size": 9.5, "axes.labelsize": 10, "pdf.fonttype": 42,
                     "axes.spines.top": False, "axes.spines.right": False})

def get_x(row):
    return int(row["rps"])

def value(row, latency):
    if not latency:
        return 100 * float(row["non_success_fraction"]) if row["non_success_fraction"] else None
    ms = row["mean_of_run_success_p99_ms"] or row["diagnostic_success_only_p99_ms"]
    return float(ms) / 1000 if ms else None

def style(row):
    if row["non_success_fraction"] and float(row["non_success_fraction"]) > .5:
        return "x"
    if row["comparison_status"] != "measured":
        return "open"
    return "solid"

def series(ax, rows, arm, latency, highlight_overlap=False):
    # Different marker outlines remain visible at identical coordinates.
    weights = {"async-pinned": (4.1, 8.2), "async-handoff": (2.65, 6.4), "reactive": (1.0, 3.8)}
    lw, ms = weights[arm] if highlight_overlap else (1.5, 4.2)
    _, color, marker = ARMS[arm]
    for a, b in zip(rows, rows[1:]):
        ys = [value(a, latency), value(b, latency)]
        if None not in ys:
            ax.plot([get_x(a), get_x(b)], ys, ":" if style(a) != "solid" or style(b) != "solid" else "-",
                    color=color, lw=lw, zorder=2)
    for row in rows:
        y = value(row, latency)
        if y is None:
            continue
        st = style(row)
        ax.plot(get_x(row), y, ls="none", marker="x" if st == "x" else marker,
                color=color, mfc=("white" if st == "open" else "none" if highlight_overlap and arm != "reactive" else color), mew=1.05, ms=ms, zorder=3)

def draw(workload, series_by_arm, out, detail=False):
    fig, (a, b) = plt.subplots(2, 1, figsize=(5.45, 5.8), sharex=True,
                               gridspec_kw={"height_ratios": [1.32, 1]})
    fig.subplots_adjust(left=.151, right=.985, bottom=.18, top=.765, hspace=1.02)
    fig.text(.151, .97, f"{workload}: {TITLES[workload]}" + (" (threshold detail)" if detail else ""), ha="left", va="top", fontsize=13, weight="bold")
    handles = [Line2D([], [], label=name, color=c, marker=m, lw=1.5, ms=4) for name,c,m in ARMS.values()]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(.131,.918), ncol=3, frameon=False,
               fontsize=9, columnspacing=1.2, handletextpad=.45)
    fig.text(.151, .83, "Dotted: limited transport or majority non-success\n"
             "×  >50% non-success   |   Open marker: transport-limited", fontsize=8, va="top")
    for ax, latency in [(a, True), (b, False)]:
        for arm in ARMS:
            series(ax, series_by_arm.get(arm, []), arm, latency, highlight_overlap=detail and not latency)
        ax.yaxis.grid(True, color="#e2e5e8", lw=.65)
        ax.xaxis.grid(True, color="#eaecee", lw=.55)
    a.set_yscale("log")
    a.set_ylim(1.45, 75)
    a.set_yticks(YLOG)
    a.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:g}"))
    a.yaxis.set_minor_locator(NullLocator())
    a.yaxis.set_minor_formatter(NullFormatter())
    a.set_ylabel("Success-only p99 (s)")
    b.set_ylim(-3, 104)
    b.set_yticks([0, 25, 50, 75, 100])
    if detail:
        peak = max(value(row, False) or 0
                   for rows in series_by_arm.values() for row in rows
                   if DETAILS[workload][0][0] <= get_x(row) <= DETAILS[workload][0][1])
        cap = next(cap for cap in (1, 2, 5, 10, 20, 50, 100) if cap >= peak)
        b.set_ylim(-.085 * cap, 1.07 * cap)
        b.set_yticks([i * cap / 5 for i in range(6)])
        b.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:g}"))
    b.set_ylabel("Non-success (%)")
    limits, ticks = DETAILS[workload] if detail else ((0, 675), OVERVIEW_TICKS)
    b.set_xlim(*limits)
    b.set_xticks(ticks, labels=[str(x) for x in ticks])
    b.xaxis.set_minor_locator(NullLocator())
    for ax in (a, b):
        if not detail:
            # Alternate baselines for the close ticks at the low-rate end.
            for tick, load in zip(ax.xaxis.get_major_ticks(), ticks):
                if load in {25, 75}:
                    tick.set_pad(25)
        ax.tick_params(axis="x", labelbottom=True, labelsize=9)
        plt.setp(ax.get_xticklabels(), rotation=55, ha="right", rotation_mode="anchor")
        ax.set_xlabel("Offered load (requests/s)", labelpad=5)
    if detail:
        b.text(.99, .95, "Coincident values share the same position.",
               transform=b.transAxes, ha="right", va="top", fontsize=7.4,
               bbox={"facecolor": "white", "edgecolor": "none", "alpha": .85, "pad": 1.5})
    suffix = "knee-linear" if detail else "linear"
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    for ax in (a, b):
        boxes = [tick.get_window_extent(renderer) for tick in ax.get_xticklabels()]
        assert all(not u.overlaps(v) for i,u in enumerate(boxes) for v in boxes[i+1:]), (workload, suffix, [(ticks[i],ticks[j], u.bounds,v.bounds) for i,u in enumerate(boxes) for j,v in enumerate(boxes) if i<j and u.overlaps(v)])
        assert all(0 <= box.x0 and box.x1 <= fig.bbox.x1 and box.y0 > ax.xaxis.label.get_window_extent(renderer).y1 for box in boxes)
    assert a.xaxis.label.get_window_extent(renderer).y0 > b.bbox.y1
    for ext in ("pdf","png"):
        fig.savefig(out/f"{workload.lower()}-{suffix}.{ext}", dpi=600)
    plt.close(fig)

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("csv",type=Path);p.add_argument("out",type=Path)
ns=p.parse_args(); ns.out.mkdir(parents=True,exist_ok=True)
data=defaultdict(lambda:defaultdict(list)); seen=set()
with ns.csv.open(newline="") as src:
    for row in csv.DictReader(src):
        key=(row["workload"],row["arm"],get_x(row))
        if row["view"] != "primary-grid": continue
        assert key not in seen and row["arm"] in ARMS and int(row["pool"])==400, key
        assert row["comparison_status"] in {"measured","transport-limited"}, key
        assert int(row["main_starts"])==int(row["validated_successes"])+int(row["main_non_success"]), key
        seen.add(key); data[key[0]][key[1]].append(row)
assert len(seen)==185
for wl, arms in data.items():
    for rows in arms.values(): rows.sort(key=get_x)
    draw(wl,arms,ns.out)
    draw(wl,arms,ns.out,detail=True)
