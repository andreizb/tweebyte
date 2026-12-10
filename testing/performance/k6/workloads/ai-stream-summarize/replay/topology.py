"""Draw the native-local benchmark topology (Figure 1) as vector PDF and 600-dpi PNG.

Usage: python3 -I topology.py <output-directory>
Labels follow the measured configuration recorded in the benchmark environment.
The script asserts that every label fits inside its box and inside the figure.
"""
import sys
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

INK, MUTED = "#3c4146", "#596068"
MVC, WEBFLUX = "#b6372b", "#295f9e"   # same hues as the MVC pinned and WebFlux series in the benchmark plots
plt.rcParams.update({"font.family": "DejaVu Sans", "pdf.fonttype": 42})

W, H = 5.45, 3.2
fig = plt.figure(figsize=(W, H))
ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, 100); ax.set_ylim(0, 58); ax.axis("off")
checks = []   # (text artist, (x0, y0, x1, y1) container in data units)

def box(x0, y0, x1, y1, title, lines, color=INK):
    ax.add_patch(FancyBboxPatch((x0, y0), x1 - x0, y1 - y0, boxstyle="round,pad=0,rounding_size=1.2",
                                fc="white", ec=color, lw=1.3))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    gap, step = 4.3, 3.45
    block = gap + (len(lines) - 1) * step
    top = cy + block / 2
    checks.append((ax.text(cx, top, title, ha="center", va="center", fontsize=8.8, weight="bold", color=color),
                   (x0, y0, x1, y1)))
    for i, s in enumerate(lines):
        checks.append((ax.text(cx, top - gap - i * step, s, ha="center", va="center", fontsize=7.7, color=MUTED),
                       (x0, y0, x1, y1)))

def arrow(x0, y0, x1, y1):
    ax.annotate("", xy=(x1, y1), xytext=(x0, y0),
                arrowprops=dict(arrowstyle="-|>", color=INK, lw=1.1, mutation_scale=8.5, shrinkA=0, shrinkB=0))

TOP, BOT = (36, 56), (10.5, 30.5)          # y ranges of the two rows
box(1, 23, 19, 43.5, "k6 2.4.0", ["open-loop", "arrival rate", "host process"])
box(25.5, TOP[0], 61, TOP[1], "Spring MVC stack", ["Tomcat", "stream executor", "T = 200, 400 or 800", "pinned or handoff dispatch"], MVC)
box(25.5, BOT[0], 61, BOT[1], "Spring WebFlux stack", ["Netty", "no per-stream thread"], WEBFLUX)
box(70, TOP[0], 99, TOP[1], "Shared AI backend", ["mock runs: calibrated", "Qwen3.5-4B timing", "live probe:", "mlx_lm.server"])
box(70, BOT[0], 99, BOT[1], "Host-native services", ["PostgreSQL 18", "Redis, Vault", "no containers on path"])

ym, yw = sum(TOP) / 2, sum(BOT) / 2
arrow(19, 36.5, 25.3, ym)
arrow(19, 30.0, 25.3, yw)
jx = 65.5
ax.plot([jx, jx], [yw, ym], color=INK, lw=1.1, solid_capstyle="butt")
for y in (ym, yw):
    ax.plot([61, jx], [y, y], color=INK, lw=1.1, solid_capstyle="butt")
    arrow(jx, y, 69.8, y)
lab = ax.text(jx, (ym + yw) / 2, "shared\nservices", ha="center", va="center", fontsize=7.2, color=MUTED,
              linespacing=1.15, bbox=dict(fc="white", ec="#d6d9dc", lw=0.6, boxstyle="round,pad=0.25"))
note = ax.text(50, 4.6, "Exported gauges are checked against the pinned settings at every application start;\n"
               "server counters record executor occupancy during each run. One stack runs at a time.",
               ha="center", va="center", fontsize=7.2, color=MUTED, linespacing=1.35)

fig.canvas.draw()
r = fig.canvas.get_renderer()
to_data = ax.transData.inverted()
for t, (x0, y0, x1, y1) in checks:
    bb = t.get_window_extent(r)
    (a0, b0), (a1, b1) = to_data.transform([(bb.x0, bb.y0), (bb.x1, bb.y1)])
    assert x0 + 0.8 <= a0 and a1 <= x1 - 0.8 and y0 + 0.6 <= b0 and b1 <= y1 - 0.6, (t.get_text(), (a0, b0, a1, b1), (x0, y0, x1, y1))
for t in (lab, note):
    bb = t.get_window_extent(r)
    assert 0 <= bb.x0 and bb.x1 <= fig.bbox.x1 and 0 <= bb.y0, t.get_text()

out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
for ext in ("pdf", "png"):
    fig.savefig(out / f"topology-native-local.{ext}", dpi=600)
print("written", out)
