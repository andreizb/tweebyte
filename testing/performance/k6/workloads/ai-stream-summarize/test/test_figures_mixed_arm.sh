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
    ls "$T/attr-fig/attribution_${a}_W1_p400_rps200_"*.png >/dev/null 2>&1 && ok "attribution figure for $a regenerated" || bad "attribution figure for $a missing: $(ls "$T/attr-fig" 2>/dev/null | head -5)"
  done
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
