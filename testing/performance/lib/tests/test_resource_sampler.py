"""Resource sampling of both drivers (k6/run_bench.sh, jmeter/run_bench.sh) against file:// scrapes.

A heap series the scrape does not contain is recorded as NaN (unavailable) and summarised as "-", never as 0 MB, and a
missing heap never hides the CPU figures. Only the drivers' sampling and summary functions are sourced; no driver
main, no services, no load tools.

    python3 testing/performance/lib/tests/test_resource_sampler.py
"""
import csv
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PERF = Path(__file__).resolve().parents[2]
DRIVERS = {"k6": PERF / "k6" / "run_bench.sh", "jmeter": PERF / "jmeter" / "run_bench.sh"}
FUNCS = {"k6": ("heap_series_bytes", "bytes_to_mb", "sample_resources", "parse_resources_summary", "parse_k6_summary",
                "print_pretty_summary"),
         "jmeter": ("heap_series_bytes", "bytes_to_mb", "sample_resources", "parse_resources_summary", "parse_jtl_summary",
                    "print_run_summary", "print_final_recap")}
CPU = "process_cpu_usage 0.25\n"
# used: 100 MiB + 50 MiB = 150 MB; committed: 150 MiB + 50 MiB = 200 MB; the nonheap areas must not be counted
HEAP = ('jvm_memory_used_bytes{area="heap",id="G1 Eden Space"} 1.048576E8\n'
        'jvm_memory_used_bytes{area="heap",id="G1 Old Gen"} 5.24288E7\n'
        'jvm_memory_used_bytes{area="nonheap",id="Metaspace"} 9.9E7\n'
        'jvm_memory_committed_bytes{area="heap",id="G1 Eden Space"} 1.572864E8\n'
        'jvm_memory_committed_bytes{area="heap",id="G1 Old Gen"} 5.24288E7\n'
        'jvm_memory_committed_bytes{area="nonheap",id="Metaspace"} 1.0E8\n')
NAN_HEAP = ('jvm_memory_used_bytes{area="heap",id="G1 Eden Space"} NaN\n'
            'jvm_memory_committed_bytes{area="heap",id="G1 Eden Space"} NaN\n')
HEAP_COLS = ("heap_used_bytes", "heap_used_mb", "heap_committed_bytes", "heap_committed_mb")


def read_rows(path):
    with Path(path).open() as fh:
        return list(csv.DictReader(fh))


class ResourceSampler(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tweebyte-sampler-test-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def bash(self, driver, script, **env):
        """Run `script` with only the listed functions of the driver sourced."""
        extract = "; ".join(f"/^{f}() {{/,/^}}/p" for f in FUNCS[driver])
        prog = f"source <(sed -n '{extract}' \"$DRIVER\"); {script}"
        r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=60,
                           env=dict(os.environ, DRIVER=str(DRIVERS[driver]), **env))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def sample(self, driver, page_text):
        """sample_resources against a file:// scrape while a short-lived process runs; returns the CSV rows."""
        url = "file:///nonexistent/scrape.prom"
        if page_text is not None:
            page = self.dir / f"{driver}-page.prom"
            page.write_text(page_text)
            url = page.as_uri()
        out = self.dir / f"{driver}-resources.csv"
        self.bash(driver, 'sleep 0.7 & pid=$!; sample_resources "$pid" 3 1 "$OUT" "$URL" 0.2; wait "$pid"',
                  OUT=str(out), URL=url)
        rows = read_rows(out)
        self.assertGreaterEqual(len(rows), 2, rows)
        return rows, out

    def summary(self, driver, csv_path):
        return self.bash(driver, 'parse_resources_summary "$CSV"', CSV=str(csv_path)).strip("\n").split("\t")

    def test_heap_series_are_summed_over_heap_areas_only(self):
        for driver in DRIVERS:
            with self.subTest(driver=driver):
                rows, out = self.sample(driver, CPU + HEAP)
                for r in rows:
                    self.assertEqual((r["cpu_usage_pct"], r["heap_used_bytes"], r["heap_used_mb"], r["heap_committed_bytes"],
                                      r["heap_committed_mb"]), ("25.000", "157286400", "150.00", "209715200", "200.00"))
                self.assertEqual(self.summary(driver, out), ["25.00", "25.00", "150.00", "150.00", "200.00", "200.00"])

    def test_a_scrape_without_heap_series_records_nan_not_zero(self):
        for driver in DRIVERS:
            for name, page in (("no heap series", CPU), ("heap series valued NaN", CPU + NAN_HEAP)):
                with self.subTest(driver=driver, page=name):
                    rows, out = self.sample(driver, page)
                    for r in rows:
                        self.assertEqual([r[c] for c in HEAP_COLS], ["NaN"] * 4, r)
                        self.assertEqual(r["cpu_usage_pct"], "25.000")
                    self.assertEqual(self.summary(driver, out), ["25.00", "25.00", "-", "-", "-", "-"],
                                     "heap unavailable, CPU still summarised")

    def test_a_failed_scrape_is_nan_everywhere(self):
        for driver in DRIVERS:
            with self.subTest(driver=driver):
                rows, out = self.sample(driver, None)
                self.assertTrue(all(r[c] == "NaN" for r in rows for c in ("cpu_usage_pct", *HEAP_COLS)), rows)
                self.assertEqual(self.summary(driver, out), ["-"] * 6)

    def test_summary_uses_only_available_samples_and_tolerates_old_csvs(self):
        mixed = self.dir / "mixed.csv"
        mixed.write_text("ts_iso,concurrency,run,cpu_usage_pct,heap_used_bytes,heap_used_mb,heap_committed_bytes,heap_committed_mb\n"
                         "t1,3,1,10.000,157286400,150.00,209715200,200.00\n"
                         "t2,3,1,30.000,NaN,NaN,NaN,NaN\n")
        legacy = self.dir / "legacy.csv"   # before heap_committed_* existed
        legacy.write_text("ts_iso,concurrency,run,cpu_usage_pct,heap_used_bytes,heap_used_mb\nt1,3,1,10.000,104857600,100.00\n")
        for driver in DRIVERS:
            with self.subTest(driver=driver):
                self.assertEqual(self.summary(driver, mixed), ["20.00", "30.00", "150.00", "150.00", "200.00", "200.00"])
                self.assertEqual(self.summary(driver, legacy), ["10.00", "10.00", "100.00", "100.00", "-", "-"])
                self.assertEqual(self.summary(driver, self.dir / "absent.csv"), ["-"] * 6)

    def test_k6_run_summary_prints_cpu_and_marks_heap_unavailable(self):
        rows, out = self.sample("k6", CPU)
        txt = self.dir / "3_1.txt"
        txt.write_text("no k6 output\n")
        text = self.bash("k6", 'RECAP_ROWS=(); print_pretty_summary "$TXT" "$OUT" 3 1',
                         TXT=str(txt), OUT=str(out), MAIN_SECS="6", WORKLOAD="ai-stream-summarize", COLLECT_RESOURCES="1")
        self.assertIn("avg_cpu_pct=25.00", text)
        self.assertIn("avg_heap_mb=-", text)
        self.assertIn("max_heap_committed_mb=-", text)
        self.assertNotIn("resources=unavailable", text)

    def test_jmeter_cells_csv_keeps_cpu_and_reports_heap_unavailable(self):
        rows, out = self.sample("jmeter", CPU)
        jtl = self.dir / "3_1_filtered.jtl"
        jtl.write_text("timeStamp,elapsed,label,responseCode,success\n1,10,x,200,true\n2,20,x,200,true\n")
        recap = self.dir / "recap"
        recap.mkdir()
        self.bash("jmeter", 'RECAP_ROWS=(); print_run_summary "$JTL" "$OUT" 3 1 > /dev/null; print_final_recap > /dev/null',
                  JTL=str(jtl), OUT=str(out), MAIN_SECS="6", WORKLOAD="w", COLLECT_RESOURCES="1", OUT_DIR=str(recap))
        cell = read_rows(recap / "cells.csv")[0]
        self.assertEqual(cell["cpu_mean"], "25.00")
        self.assertEqual((cell["heap_mean_mb"], cell["heap_committed_mean_mb"]), ("-", "-"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
