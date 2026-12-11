"""Render latency and outcome panels from the checked-in selected measurements."""
import csv
import sys
from collections import defaultdict
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter, NullFormatter, NullLocator
from grid import load_grid

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
POINTS = OUT / 'plotted-points.csv'
ARMS = {  # label, colour, marker, marker size, line width (larger first so coincident points stay visible)
    "async-pinned": ("MVC pinned", "#b6372b", "o", 5.6, 1.5),
    "async-handoff": ("MVC handoff", "#00816a", "s", 4.4, 1.25),
    "reactive": ("WebFlux", "#295f9e", "^", 3.6, 1.0),
}
WIDTH_IN = 5.46
plt.rcParams.update({"font.size": 8, "axes.labelsize": 8.5, "xtick.labelsize": 8, "ytick.labelsize": 8,
                     "legend.fontsize": 7.6, "pdf.fonttype": 42, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.linewidth": 0.7})

_, _, rows = load_grid(Path(__file__).resolve().parent / 'data')
data = defaultdict(lambda: defaultdict(list))
for row in rows:
    data[row['workload']][row['arm']].append(row)

def rate(r):
    return int(r["rps"])

def p99_s(r):
    ms = r["mean_of_run_success_p99_ms"] or r["diagnostic_success_only_p99_ms"]
    return float(ms) / 1000 if ms else None

def fail_pct(r):
    return 100 * (int(r["main_non_success"]) / int(r["main_starts"]))

def style(r):
    if fail_pct(r) > 50:
        return "x"
    return "open" if r["comparison_status"] != "measured" else "solid"

# --- drawing ----------------------------------------------------------------------------------
def legend(fig, ax):
    grey = "#4a4f55"
    arms = [Line2D([], [], color=c, marker=m, ms=ms, lw=lw, label=name) for name, c, m, ms, lw in ARMS.values()]
    keys = [Line2D([], [], color=grey, marker="o", mfc="white", ms=4.4, lw=1.0, ls=":", label="transport-limited"),
            Line2D([], [], color=grey, marker="x", ms=4.4, lw=1.0, ls=":", label=">50% not successful")]
    # Column-major fill of a 3-column legend: arms on the first row, marker key on the second.
    handles = [arms[0], keys[0], arms[1], keys[1], arms[2]]
    return ax.legend(handles=handles, loc="lower left", bbox_to_anchor=(0, 1.03), ncol=3, frameon=False,
                     borderaxespad=0, handlelength=2.1, handletextpad=0.45, columnspacing=1.05)

def draw(workload, latency, height):
    fig, ax = plt.subplots(figsize=(WIDTH_IN, height))
    value = p99_s if latency else fail_pct
    for arm, (name, color, marker, ms, lw) in ARMS.items():
        pts = sorted(data[workload].get(arm, []), key=rate)
        for a, b in zip(pts, pts[1:]):
            ya, yb = value(a), value(b)
            if ya is None or yb is None:
                continue
            dotted = style(a) != "solid" or style(b) != "solid"
            ax.plot([rate(a), rate(b)], [ya, yb], ls=":" if dotted else "-", color=color, lw=lw, zorder=2)
        for r in pts:
            y = value(r)
            if y is None:
                continue
            s = style(r)
            ax.plot(rate(r), y, ls="none", marker="x" if s == "x" else marker, ms=ms + (0.6 if s == "x" else 0),
                    mew=1.1, color=color, mfc="white" if s == "open" else color, zorder=3)
    ax.set_xlim(0, 670)
    ticks = list(range(0, 651, 50))
    ax.set_xticks(ticks, labels=[str(t) for t in ticks])
    ax.xaxis.set_minor_locator(NullLocator())
    ax.set_xlabel("Offered load (requests/s)")
    if latency:
        ax.set_yscale("log")
        ax.set_ylim(1.45, 75)
        ax.set_yticks([2, 5, 10, 20, 40, 60])
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
        ax.yaxis.set_minor_locator(NullLocator())
        ax.yaxis.set_minor_formatter(NullFormatter())
        ax.set_ylabel("p99 of successes (s)")
    else:
        ax.set_ylim(-3, 104)
        ax.set_yticks([0, 25, 50, 75, 100])
        ax.set_ylabel("Not successful (%)")
    ax.grid(True, axis="both", color="#e3e6e9", lw=0.6)
    ax.set_axisbelow(True)
    leg = legend(fig, ax)
    fig.subplots_adjust(left=0.105, right=0.985, bottom=0.185 if latency else 0.215, top=0.8 if latency else 0.765)
    # Layout checks: no overlapping tick labels, legend inside the figure and clear of the axes.
    fig.canvas.draw()
    rend = fig.canvas.get_renderer()
    boxes = [t.get_window_extent(rend) for t in ax.get_xticklabels()]
    assert all(not u.overlaps(v) for i, u in enumerate(boxes) for v in boxes[i + 1:]), workload
    lb = leg.get_window_extent(rend)
    assert lb.x0 >= 0 and lb.x1 <= fig.bbox.x1 and lb.y1 <= fig.bbox.y1 and lb.y0 >= ax.bbox.y1, (workload, lb, fig.bbox)
    stem = f"{workload.lower()}-{'p99' if latency else 'nonsuccess'}"
    for ext in ("pdf", "png"):
        fig.savefig(OUT / f"{stem}.{ext}", dpi=600)
    plt.close(fig)
    return stem

made = []
for wl in ("W0", "W1", "W2"):
    made.append(draw(wl, True, 2.45))
    made.append(draw(wl, False, 2.05))
if POINTS:
    with POINTS.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["workload", "arm", "rps", "n_runs", "launched_starts", "validated_successes", "not_successful_pct",
                    "p99_s", "status", "marker", "sources"])
        for wl in ("W0", "W1", "W2"):
            for arm in ARMS:
                for r in sorted(data[wl].get(arm, []), key=rate):
                    w.writerow([wl, arm, rate(r), r["n_runs"], r["main_starts"], r["validated_successes"],
                                f"{fail_pct(r):.2f}", f"{p99_s(r):.3f}", r["comparison_status"], style(r), r["sources"]])
print("drew", ", ".join(made))
