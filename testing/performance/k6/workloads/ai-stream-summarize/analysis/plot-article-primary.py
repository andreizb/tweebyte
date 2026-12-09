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
TICKS = [10, 25, 50, 100, 150, 200, 300, 400, 500, 650]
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

def series(ax, rows, arm, latency):
    _, color, marker = ARMS[arm]
    for a, b in zip(rows, rows[1:]):
        ys = [value(a, latency), value(b, latency)]
        if None not in ys:
            ax.plot([get_x(a), get_x(b)], ys, ":" if style(a) != "solid" or style(b) != "solid" else "-",
                    color=color, lw=1.5, zorder=2)
    for row in rows:
        y = value(row, latency)
        if y is None:
            continue
        st = style(row)
        ax.plot(get_x(row), y, ls="none", marker="x" if st == "x" else marker,
                color=color, mfc="white" if st == "open" else color, mew=1.05, ms=4.2, zorder=3)

def draw(workload, series_by_arm, out, scale="log", zoom=None):
    fig, (a, b) = plt.subplots(2, 1, figsize=(5.45, 4.65), sharex=True,
                               gridspec_kw={"height_ratios": [1.32, 1]})
    fig.subplots_adjust(left=.151, right=.985, bottom=.158 if scale=="log" else .138, top=.735, hspace=.30)
    fig.text(.151, .97, f"{workload}: {TITLES[workload]}", ha="left", va="top", fontsize=13, weight="bold")
    handles = [Line2D([], [], label=name, color=c, marker=m, lw=1.5, ms=4) for name,c,m in ARMS.values()]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(.131,.918), ncol=3, frameon=False,
               fontsize=9, columnspacing=1.2, handletextpad=.45)
    fig.text(.151, .83, "Dotted: limited transport or majority non-success\n"
             "×  >50% non-success   |   Open marker: transport-limited", fontsize=8, va="top")
    for ax, latency in [(a, True), (b, False)]:
        for arm, rows in series_by_arm.items():
            series(ax, rows, arm, latency)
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
    b.set_ylabel("Non-success (%)")
    b.set_xlabel("Offered load (requests/s)" + (" · log scale" if scale == "log" else ""))
    b.set_xscale(scale)
    b.xaxis.set_minor_locator(NullLocator())
    b.xaxis.set_minor_formatter(NullFormatter())
    b.set_xlim(*(zoom if zoom else (8.5, 740) if scale == "log" else (0, 680)))
    ticks = ([100, 120, 130, 140, 150, 160] if workload == "W2" else [175, 190, 195, 200, 205, 210, 215, 225]) if zoom else (TICKS if scale == "log" else [10,100,200,300,400,500,650])
    b.set_xticks(ticks, labels=[str(x) for x in ticks])
    if scale == "log":
        plt.setp(b.get_xticklabels(), rotation=25, ha="right", rotation_mode="anchor", fontsize=9)
    suffix = "knee-linear-preview" if zoom else scale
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
    if wl=="W1":
        draw(wl,arms,ns.out,"linear")
        draw(wl,arms,ns.out,"linear",(173,228))
