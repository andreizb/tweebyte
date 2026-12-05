#!/usr/bin/env bash
# Do the trend and attribution figures regenerate from a MIXED-ARM fixture (async-pinned, async-handoff, reactive)?
# Drives the real ingest -> report -> plot (Java), gen-figures.py (trend) and gen-attribution-figures.py.
#   bash .../test/test_figures_mixed_arm.sh        (needs JDK 21 + the built analysis jar or Maven; matplotlib for the .py figures)
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
W="$(cd "$HERE/.." && pwd)"
ANA="$W/analysis"
JAR="$ANA/target/analysis-0.0.1-SNAPSHOT.jar"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
pass=0; fail=0; skip=0
ok()   { pass=$((pass+1)); echo "ok   - $1"; }
bad()  { fail=$((fail+1)); echo "FAIL - $1"; }
skp()  { skip=$((skip+1)); echo "SKIP - $1"; }
[[ -f "$JAR" ]] || (cd "$ANA" && mvn -q -B -DskipTests package) || { echo "cannot build the analysis jar"; exit 2; }

python3 "$W/fixtures/make_mixed_arm_tree.py" "$T/tree" >/dev/null
java -jar "$JAR" ingest --results-root "$T/tree/runs" --out "$T/runs.csv" > "$T/ingest.log" 2>&1
grep -q "skipped 1 run" "$T/ingest.log" && ok "ingest skips the failed attempt (evidence stays on disk)" || bad "failed attempt not skipped: $(grep skipped "$T/ingest.log")"
[[ "$(($(wc -l < "$T/runs.csv") - 1))" == "12" ]] && ok "12 runs ingested (4 rates x 3 arms)" || bad "run count $(($(wc -l < "$T/runs.csv") - 1))"
java -jar "$JAR" report --runs-csv "$T/runs.csv" --out "$T/cells.csv" --bootstrap-samples 50 > "$T/report.log" 2>&1
arms="$(python3 -c "import csv;print(' '.join(sorted({r['arm'] for r in csv.DictReader(open('$T/cells.csv'))})))")"
[[ "$arms" == "async-handoff async-pinned reactive" ]] && ok "cells.csv carries three separate arms" || bad "arms: $arms"
PYTHONPATH="$W/fixtures" python3 - "$T/cells.csv" <<'EOF' && ok "CPU/heap per cell = main-window samples only (outliers outside main and a NaN sample excluded)" || bad "CPU/heap windowing"
import csv, sys
from make_mixed_arm_tree import RESOURCES
bad = []
for r in csv.DictReader(open(sys.argv[1])):
    rps = int(r["target_rps"])
    if r["arm"] in RESOURCES:
        cpu, heap = RESOURCES[r["arm"]](rps)
        got = (float(r["cpu_avg"]), float(r["cpu_max"]), float(r["heap_used_max_mb"]), r["resource_samples"], r["resource_window"])
        if got != (round(cpu, 3), round(cpu, 3), round(heap, 3), "20", "main"):
            bad.append((r["arm"], rps, got, (cpu, heap)))
if bad:
    print(bad)
sys.exit(1 if bad else 0)
EOF
python3 - "$T/cells.csv" <<'EOF' && ok "arm without resource samples keeps CPU/heap EMPTY (missing), not 0" || bad "handoff CPU/heap should be empty"
import csv, sys
rows = [r for r in csv.DictReader(open(sys.argv[1])) if r["arm"] == "async-handoff"]
sys.exit(0 if rows and all(r["cpu_avg"] == "" and r["heap_used_max_mb"] == "" and r["resource_samples"] == "0" for r in rows) else 1)
EOF
grep -q "Paired tests (async-handoff vs async-pinned" "$T/report.log" && ok "report compares handoff vs pinned" || bad "no handoff-vs-pinned comparison"

java -jar "$JAR" plot --stats-csv "$T/cells.csv" --out-dir "$T/java-fig" --width 800 --height 450 --dpi 72 > "$T/plot.log" 2>&1
n=$(ls "$T/java-fig"/target_rps_scaling_*.png 2>/dev/null | wc -l); [[ "$n" -ge 1 ]] && ok "Java trend plot (target_rps_scaling) regenerated" || bad "no Java trend plot ($(tail -3 "$T/plot.log"))"
for a in async-pinned async-handoff reactive; do
  grep -q "series \[.*\] $a pool=\|series \[.*\] $a " "$T/plot.log" && ok "Java trend plot draws a separate '$a' series" || bad "series $a missing: $(grep series "$T/plot.log" | head -3)"
done
ls "$T/java-fig"/pool_size_scaling_*handoff*.png >/dev/null 2>&1 && ok "pool-size plot keeps handoff in its own figure" || bad "handoff pool-size figure missing"

if python3 -c "import matplotlib" 2>/dev/null; then
  python3 "$ANA/gen-figures.py" --cells-csv "$T/cells.csv" --out-dir "$T/py-fig" > "$T/genfig.log" 2>&1
  for f in latency_percentiles p99_ratio delivered_rps errors_drops cpu_heap server_evidence; do
    ls "$T/py-fig/${f}_"*.png >/dev/null 2>&1 && ok "trend figure $f regenerated" || bad "trend figure $f missing ($(tail -2 "$T/genfig.log"))"
  done
  # pool sweep: three pools under ONE campaign label must give three figure groups, never one zig-zag line
  python3 - "$T/cells.csv" "$T/sweep-cells.csv" <<'EOF'
import csv, sys
rows = [r for r in csv.DictReader(open(sys.argv[1])) if r["arm"] == "async-pinned"]
out = []
for pool, f in (("200", 0.5), ("400", 1.0), ("800", 2.0)):
    for r in rows:
        out.append(dict(r, pool_size=pool, target_rps=str(int(int(r["target_rps"]) * f)), campaign="c.pool-sweep"))
w = csv.DictWriter(open(sys.argv[2], "w", newline=""), fieldnames=list(rows[0])); w.writeheader(); w.writerows(out)
EOF
  python3 "$ANA/gen-figures.py" --cells-csv "$T/sweep-cells.csv" --out-dir "$T/sweep-fig" > "$T/sweep.log" 2>&1
  n=$(ls "$T/sweep-fig"/latency_percentiles_*c.pool-sweep_p{200,400,800}_*.png 2>/dev/null | wc -l)
  [[ "$n" == "3" ]] && ok "trend figures are grouped by pool size (3 pools -> 3 figures)" || bad "pool grouping: $n figures ($(ls "$T/sweep-fig" | head -3))"
  ANA="$ANA" python3 - <<'EOF' && ok "p99-ratio H1 line is at 5.0, labelled as the manuscript's threshold" || bad "H1 line constants"
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("genfig", os.environ["ANA"] + "/gen-figures.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
sys.exit(0 if m.H1_P99_RATIO == 5.0 and m.H1_LABEL == "H1 threshold (MVC/WebFlux p99 ratio > 5)" else 1)
EOF
  python3 "$ANA/gen-attribution-figures.py" --results-root "$T/tree" --out-dir "$T/attr-fig" --summary-out "$T/attr.csv" --rps 200 > "$T/attr.log" 2>&1
  rc=$?; [[ $rc -eq 0 ]] && ok "attribution script runs from a campaign layout (no hardcoded paths)" || bad "attribution failed rc=$rc: $(tail -3 "$T/attr.log")"
  c="$(python3 - <<EOF
import csv
rows=list(csv.DictReader(open('$T/attr.csv')))
print(len(rows), ' '.join(sorted({r['arm'] for r in rows})))
EOF
)"
  [[ "$c" == "12 async-handoff async-pinned reactive" ]] && ok "attribution summary: 12 runs, 3 arms, failed attempt excluded" || bad "attribution summary: $c"
  for a in async-pinned async-handoff reactive; do
    ls "$T/attr-fig/attribution_${a}_W1_sse_p400_rps200_k150_canonical_mock_"*.png >/dev/null 2>&1 && ok "attribution figure for $a regenerated" || bad "attribution figure for $a missing: $(ls "$T/attr-fig" 2>/dev/null | head -5)"
  done
  PYTHONPATH="$W/fixtures" python3 - "$T/attr.csv" <<'EOF' && ok "attribution aggregates use the main window only (occupancy = busy delta / main span)" || bad "attribution main-window aggregation"
import csv, sys
from make_mixed_arm_tree import PINNED, HANDOFF
rows = list(csv.DictReader(open(sys.argv[1])))
want = {"async-pinned": PINNED, "async-handoff": HANDOFF}
bad = []
for r in rows:
    rps = int(r["label"].split("_rps")[1].split("_")[0])
    if r["window"] != "main" or abs(float(r["window_s"]) - 100.0) > 1e-9:
        bad.append((r["label"], r["window"], r["window_s"]))
    elif r["arm"] in want and abs(float(r["occupied_workers_mean"]) - want[r["arm"]][rps][1]) > 1e-6:
        bad.append((r["label"], r["occupied_workers_mean"], want[r["arm"]][rps][1]))
if bad:
    print(bad)
sys.exit(1 if bad else 0)
EOF
  python3 - "$T/attr.csv" <<'EOF' && ok "attribution labels carry transport, tokens, prompt and backend (probe configurations never share a label)" || bad "attribution label"
import csv, sys
r = next(csv.DictReader(open(sys.argv[1])))
sys.exit(0 if "_sse_" in r["label"] and "_k150_canonical_mock_" in r["label"] else 1)
EOF
  python3 - <<EOF && ok "unavailable scrape cells stay empty in the attribution summary (not 0)" || bad "reactive row has fabricated zeros"
import csv, sys
rows=[r for r in csv.DictReader(open('$T/attr.csv')) if r['arm']=='reactive']
sys.exit(0 if rows and all(r['pool_active_max']=='' and r['occupied_workers_mean']=='' for r in rows) else 1)
EOF
  python3 - <<EOF && ok "handoff executor-task delta is a labelled diagnostic, far above its stream count" || bad "tasks diag"
import csv, sys
r=[r for r in csv.DictReader(open('$T/attr.csv')) if r['arm']=='async-handoff' and r['label'].find('rps200')>0][0]
sys.exit(0 if float(r['executor_tasks_delta_diag'])>1000 else 1)
EOF
else
  skp "matplotlib not installed: trend/attribution .py figures not exercised (Java figures above still ran)"
fi
echo "---- $pass passed, $fail failed, $skip skipped"
[[ "$fail" -eq 0 ]]
