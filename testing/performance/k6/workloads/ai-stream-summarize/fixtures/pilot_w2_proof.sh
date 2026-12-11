#!/usr/bin/env bash
# Short pilot: ONE valid W2 stream + ONE deliberately truncated HTTP 200, through the real k6 script
# and the real Java ingest/report, with an assertion on the exported statistics. No stack, no load.
#
#   K6_BIN=/opt/homebrew/bin/k6 ./testing/performance/k6/workloads/ai-stream-summarize/fixtures/pilot_w2_proof.sh [out-dir]
#
# Needs: k6 v1.7.1 (repo pin), python3, JDK 21 + Maven (to build the analysis jar once).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
W="$(cd "$HERE/.." && pwd)"
K6="${K6_BIN:-$(command -v k6 || true)}"
OUT="${1:-${TMPDIR:-/tmp}/tweebyte-w2-pilot}"
[[ -n "$K6" && -x "$K6" ]] || { echo "k6 not found: set K6_BIN (repo pins v1.7.1)" >&2; exit 2; }
"$K6" version | head -1
JAR="$W/analysis/target/analysis-0.0.1-SNAPSHOT.jar"
[[ -f "$JAR" ]] || (cd "$W/analysis" && mvn -q -B -DskipTests package)
rm -rf "$OUT"; mkdir -p "$OUT"
# 1) real script.js in actual k6: case 1 = valid W2 stream, case 2 = truncated 200 (HTTP-clean end after 40 events)
python3 "$HERE/run_fixture_check.py" --k6 "$K6" --out-dir "$OUT/raw" --cases valid,truncated
# 2) the existing Java pipeline
java -jar "$JAR" ingest --results-root "$OUT/raw" --out "$OUT/runs.csv" >/dev/null
java -jar "$JAR" report --runs-csv "$OUT/runs.csv" --out "$OUT/cells.csv" --bootstrap-samples 200 >/dev/null
# 3) assert on the exported CSVs
python3 "$HERE/assert_exported_stats.py" "$OUT"
echo "artifacts: $OUT/runs.csv $OUT/cells.csv $OUT/raw/*/1_*_outcomes.jsonl"
