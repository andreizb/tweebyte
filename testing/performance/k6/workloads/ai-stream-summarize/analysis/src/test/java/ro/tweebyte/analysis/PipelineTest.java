package ro.tweebyte.analysis;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import picocli.CommandLine;

import java.io.BufferedReader;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

/** Drives the REAL ingest + report commands over synthetic result trees. */
class PipelineTest {

    static List<Map<String, String>> csv(Path p) throws IOException {
        List<Map<String, String>> out = new ArrayList<>();
        try (BufferedReader r = Files.newBufferedReader(p)) {
            String[] h = r.readLine().split(",", -1);
            String line;
            while ((line = r.readLine()) != null) {
                String[] f = line.split(",", -1);
                Map<String, String> m = new LinkedHashMap<>();
                for (int i = 0; i < h.length; i++) m.put(h[i], i < f.length ? f[i] : "");
                out.add(m);
            }
        }
        return out;
    }

    static int run(String... args) {
        return new CommandLine(new AnalysisCli()).execute(args);
    }

    /** One run: n successes with durations base..base+n-1 ms*1000 (so percentiles are hand-checkable). */
    static void addRun(Path root, String dirName, String workload, String stack, String dispatch, int rps, int rep,
                       String campaign, int successes, long baseMs, int incomplete, boolean gz) throws Exception {
        TestTree t = new TestTree();
        for (int i = 0; i < successes; i++) t.main(1_000L + i * 500L, baseMs + i * 1_000L, "success", "");
        for (int i = 0; i < incomplete; i++) t.main(60_000L + i * 500L, 800, "incomplete", "short_stream");
        int recorded = successes + incomplete;
        Path dir = root.resolve(dirName);
        t.write(dir, rps, rep, t.summaryJson(workload, stack, rps, dispatch, workload + "." + stack + "." + rep, rep, campaign,
                recorded, recorded, incomplete, incomplete, 0), gz);
    }

    @Test
    void truncated200NeverEntersExportedSuccessStatistics(@TempDir Path dir) throws Exception {
        Path root = dir.resolve("res");
        addRun(root, "results_a", "W2", "async", "", 100, 1, "camp", 10, 2_000, 0, false);     // valid
        addRun(root, "results_b", "W2", "async", "", 100, 2, "camp", 0, 0, 10, false);          // all truncated 200s
        Path runs = dir.resolve("runs.csv"), cells = dir.resolve("cells.csv");
        assertEquals(0, run("ingest", "--results-root", root.toString(), "--out", runs.toString()));
        List<Map<String, String>> r = csv(runs);
        Map<String, String> valid = r.stream().filter(x -> "1".equals(x.get("rep"))).findFirst().orElseThrow();
        Map<String, String> broken = r.stream().filter(x -> "2".equals(x.get("rep"))).findFirst().orElseThrow();
        assertEquals("10", valid.get("success_count"));
        assertEquals("0", broken.get("success_count"));
        assertEquals("", broken.get("success_p99"));               // no success -> no p99, never 0
        assertEquals("10", broken.get("err_incomplete"));
        assertEquals("10", broken.get("out_incomplete"));
        assertEquals("0.000", broken.get("success_completion_rps"));

        assertEquals(0, run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "200"));
        Map<String, String> cell = csv(cells).get(0);
        assertEquals("1", cell.get("n_runs"), "all-failed run is quarantined, not a contributing run");
        assertEquals("10", cell.get("pooled_n"), "only the 10 validated successes are pooled");
        assertEquals("10", cell.get("incomplete_total"));
        assertEquals("1", cell.get("quarantined_n_runs"));
    }

    @Test
    void sharedRunIsIngestedOncePerLabelAndFormsACellInEach(@TempDir Path dir) throws Exception {
        // one execution needed by two campaign groups (e.g. a primary knee cell that a transition cell reuses)
        Path root = dir.resolve("res");
        addRun(root, "results_a", "W1", "async", "pinned", 200, 1, "c.primary", 10, 2_000, 0, false);
        addRun(root, "results_b", "W1", "async", "pinned", 200, 2, "c.primary", 10, 3_000, 0, false);
        Path aliases = dir.resolve("plan.reuse-map.tsv");
        Files.writeString(aliases, "# run_id<TAB>alias label\nW1.async.1\tc.transition\nW1.async.2\tc.transition\n"
                + "W1.async.9\tc.transition\n");
        Path runs = dir.resolve("runs.csv"), cells = dir.resolve("cells.csv");
        assertEquals(0, run("ingest", "--results-root", root.toString(), "--out", runs.toString(),
                "--campaign-aliases", aliases.toString()));
        List<Map<String, String>> r = csv(runs);
        assertEquals(4, r.size(), "2 runs, each under its own label and the alias label (an unknown run id adds nothing)");
        assertEquals(2, r.stream().filter(x -> "c.transition".equals(x.get("campaign"))).count());
        assertEquals(r.stream().filter(x -> "c.primary".equals(x.get("campaign"))).map(x -> x.get("success_p99")).sorted().toList(),
                r.stream().filter(x -> "c.transition".equals(x.get("campaign"))).map(x -> x.get("success_p99")).sorted().toList(),
                "the alias rows are the same runs (same statistics)");
        assertEquals(0, run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "50"));
        List<Map<String, String>> c = csv(cells);
        assertEquals(2, c.size());
        for (Map<String, String> cell : c) assertEquals("2", cell.get("n_runs"), cell.get("campaign"));
        assertEquals(c.get(0).get("e2e_p99_mean"), c.get(1).get("e2e_p99_mean"));
        // without the alias file nothing is duplicated
        assertEquals(0, run("ingest", "--results-root", root.toString(), "--out", runs.toString()));
        assertEquals(2, csv(runs).size());
    }

    @Test
    void pooledP99AndMeanOfRunP99AreSeparateLabelledColumns(@TempDir Path dir) throws Exception {
        Path root = dir.resolve("res");
        // run 1: durations 1..100 s   -> run p99 = 99.01 s ; run 2: durations 1..10 s -> p99 = 9.91 s
        addRun(root, "results_a", "W1", "reactive", "", 100, 1, "camp", 100, 1_000, 0, false);
        addRun(root, "results_b", "W1", "reactive", "", 100, 2, "camp", 10, 1_000, 0, true);
        Path runs = dir.resolve("runs.csv"), cells = dir.resolve("cells.csv");
        run("ingest", "--results-root", root.toString(), "--out", runs.toString());
        run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "200");
        Map<String, String> c = csv(cells).get(0);
        double meanOfP99 = Double.parseDouble(c.get("e2e_p99_mean"));
        double pooled = Double.parseDouble(c.get("pooled_p99"));
        assertEquals((99_010.0 + 9_910.0) / 2, meanOfP99, 1.0);
        assertEquals(c.get("e2e_p99_mean"), c.get("p99_of_runs_mean"));
        assertEquals(110, Integer.parseInt(c.get("pooled_n")));
        // exact pooled p99 of 1..100 and 1..10 (seconds): 110 values, idx = .99*109 = 107.91
        double[] all = new double[110];
        for (int i = 0; i < 100; i++) all[i] = 1_000.0 * (i + 1);
        for (int i = 0; i < 10; i++) all[100 + i] = 1_000.0 * (i + 1);
        Arrays.sort(all);
        assertEquals(Stats.percentile(all, 0.99), pooled, 1.0);
        assertNotEquals(meanOfP99, pooled, 1.0, "pooled and mean-of-run p99s are different statistics");
        assertEquals("100000.000", c.get("pooled_max"));
        assertEquals("70", c.get("pooled_gt30"));     // values > 30 s: run1 70 (31..100); run2 none
        assertEquals("55", c.get("pooled_gt45"));     // run1: 46..100 = 55
        assertTrue(c.get("pooled_basis").startsWith("pooled-raw-successes"));
    }

    @Test
    void bootstrapCiIsReproducibleAndSeedControlsIt(@TempDir Path dir) throws Exception {
        Path root = dir.resolve("res");
        // 8 runs with clearly different tails so the resampled means are many and distinct
        for (int rep = 1; rep <= 8; rep++) addRun(root, "results_" + rep, "W1", "async", "", 200, rep, "camp", 20, 1_000L * rep * rep, 0, false);
        Path runs = dir.resolve("runs.csv");
        run("ingest", "--results-root", root.toString(), "--out", runs.toString());
        Path c1 = dir.resolve("c1.csv"), c2 = dir.resolve("c2.csv"), c3 = dir.resolve("c3.csv");
        run("report", "--runs-csv", runs.toString(), "--out", c1.toString(), "--bootstrap-samples", "40");
        run("report", "--runs-csv", runs.toString(), "--out", c2.toString(), "--bootstrap-samples", "40");
        run("report", "--runs-csv", runs.toString(), "--out", c3.toString(), "--bootstrap-samples", "40", "--seed", "7");
        assertEquals(Files.readString(c1), Files.readString(c2), "same seed -> byte-identical report");
        Map<String, String> a = csv(c1).get(0), b = csv(c3).get(0);
        assertEquals("20261205", a.get("bootstrap_seed"));
        assertEquals("7", b.get("bootstrap_seed"));
        assertNotEquals(a.get("e2e_p99_ci_low") + "/" + a.get("e2e_p99_ci_high"), b.get("e2e_p99_ci_low") + "/" + b.get("e2e_p99_ci_high"));
    }

    @Test
    void handoffAndPinnedAreSeparateCellsWithSeparateArmLabels(@TempDir Path dir) throws Exception {
        Path root = dir.resolve("res");
        for (int rep = 1; rep <= 2; rep++) {
            addRun(root, "p" + rep, "W0", "async", "pinned", 210, rep, "camp", 10, 2_000, 0, false);
            addRun(root, "h" + rep, "W0", "async", "handoff", 210, rep, "camp", 10, 1_000, 0, false);
            addRun(root, "r" + rep, "W0", "reactive", "", 210, rep, "camp", 10, 1_500, 0, false);
        }
        Path runs = dir.resolve("runs.csv"), cells = dir.resolve("cells.csv");
        run("ingest", "--results-root", root.toString(), "--out", runs.toString());
        run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "100");
        List<Map<String, String>> c = csv(cells);
        assertEquals(3, c.size());
        List<String> arms = c.stream().map(x -> x.get("arm")).sorted().toList();
        assertEquals(List.of("async-handoff", "async-pinned", "reactive"), arms);
        Map<String, String> h = c.stream().filter(x -> "async-handoff".equals(x.get("arm"))).findFirst().orElseThrow();
        assertEquals("2", h.get("n_runs"));
        assertEquals("handoff", h.get("dispatch_mode"));
    }

    @Test
    void legacyRunsStayIngestibleAndNewFieldsAreUnavailable(@TempDir Path dir) throws Exception {
        Path d = dir.resolve("res/results_ai_streaming_20260428_022904_dXSOMo");
        Files.createDirectories(d);
        Files.writeString(d.resolve("200_1.txt"), "{\n \"workload\": \"W1\", \"transport\": \"sse\", \"target_rps\": 200, \"pool_size\": \"400\","
                + " \"stack\": \"async\", \"reject_policy\": \"abort\", \"requests\": 100, \"errors\": 0, \"cancels\": 0, \"dropped\": 0,"
                + " \"e2e_ms\": {\"p50\": 1, \"p95\": 2, \"p99\": 3, \"p999\": 4}, \"ttft_ms\": {\"p50\": 1, \"p95\": 1, \"p99\": 1},"
                + " \"e2e_failed_ms\": {\"count\": 0}, \"campaign\": \"old\", \"calibration_tag\": \"t\"}\n");
        Path runs = dir.resolve("runs.csv"), cells = dir.resolve("cells.csv");
        assertEquals(0, run("ingest", "--results-root", dir.resolve("res").toString(), "--out", runs.toString()));
        Map<String, String> r = csv(runs).get(0);
        assertEquals("", r.get("evidence_level"));
        assertEquals("", r.get("success_p99"));
        assertEquals("", r.get("attempted_main"));
        assertEquals(0, run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "100"));
        Map<String, String> c = csv(cells).get(0);
        assertEquals("legacy-summary", c.get("evidence_level"));
        assertEquals("unavailable-legacy", c.get("pooled_basis"));
        assertEquals("", c.get("pooled_p99"));
        assertEquals("", c.get("success_completion_rps_mean"));
        assertEquals("legacy-unwindowed", c.get("resource_window"));
        assertEquals("3.000", c.get("e2e_p99_mean"));
        assertEquals("async-pinned", c.get("arm"));
    }

    @Test
    void campaignAttemptsThatAreNotOkNeverEnterTheStatistics(@TempDir Path dir) throws Exception {
        Path root = dir.resolve("runs");
        for (String[] a : new String[][]{{"attempt-1", "failed"}, {"attempt-2", "ok"}, {"attempt-3", "interrupted"}}) {
            Path adir = root.resolve("run-x").resolve(a[0]);
            addRun(adir, "results_z", "W1", "async", "", 100, 1, "camp", a[1].equals("ok") ? 10 : 7, 1_000, 0, false);
            Files.writeString(adir.resolve("provenance.json"), "{\"status\":\"" + a[1] + "\"}");
        }
        Path runs = dir.resolve("runs.csv");
        run("ingest", "--results-root", root.toString(), "--out", runs.toString());
        List<Map<String, String>> r = csv(runs);
        assertEquals(1, r.size());
        assertEquals("10", r.get(0).get("success_count"));
    }

    @Test
    void resourceSamplesAreWindowedToTheMainWindow(@TempDir Path dir) throws Exception {
        Path root = dir.resolve("res");
        addRun(root, "results_a", "W1", "async", "", 100, 1, "camp", 10, 1_000, 0, false);
        Path d = root.resolve("results_a");
        String t0 = java.time.Instant.ofEpochMilli(TestTree.T0).toString();
        String inside = java.time.Instant.ofEpochMilli(TestTree.T0 + 30_000).toString();
        String outside = java.time.Instant.ofEpochMilli(TestTree.T0 - 30_000).toString();
        Files.writeString(d.resolve("100_1_resources.csv"), "ts_iso,concurrency,run,cpu_usage_pct,heap_used_bytes,heap_used_mb,heap_committed_bytes,heap_committed_mb\n"
                + outside + ",100,1,99.0,1,100.0,1,1\n" + inside + ",100,1,10.0,1,200.0,1,1\n" + t0 + ",100,1,20.0,1,300.0,1,1\n");
        Path runs = dir.resolve("runs.csv"), cells = dir.resolve("cells.csv");
        run("ingest", "--results-root", root.toString(), "--out", runs.toString());
        run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "100");
        Map<String, String> c = csv(cells).get(0);
        assertEquals("main", c.get("resource_window"));
        assertEquals("15.000", c.get("cpu_avg"), "the 99% sample taken before the main window must be excluded");
        assertEquals("2", c.get("resource_samples"));
    }

    static final String RES_HEADER = "ts_iso,concurrency,run,cpu_usage_pct,heap_used_bytes,heap_used_mb,heap_committed_bytes,heap_committed_mb\n";

    /** A buffered W1 run whose summary carries the server TTFT header value, plus a main-window resources.csv. */
    private static void addBufferedRun(Path root, String dir, String stack, String dispatch, int rep, String resourceRows)
            throws Exception {
        TestTree t = new TestTree();
        t.transport = "buffered";
        for (int i = 0; i < 10; i++) t.main(1_000L + i * 500L, 1_234L + i, "success", "");
        String summary = t.summaryJson("W1", stack, 100, dispatch, "W1." + stack + "." + rep, rep, "camp", 10, 10, 0, 0, 0)
                .replace("\"ttft_ms\": {}", "\"ttft_ms\": {\"p50\": 123.456, \"p95\": 123.456, \"p99\": 123.456}");
        Path d = root.resolve(dir);
        t.write(d, 100, rep, summary, false);
        Files.writeString(d.resolve("100_" + rep + "_resources.csv"), RES_HEADER + resourceRows);
    }

    private static String sample(long offMs, int rep, String cpuHeap) {
        return java.time.Instant.ofEpochMilli(TestTree.T0 + offMs) + ",100," + rep + "," + cpuHeap + "\n";
    }

    @Test
    void csvOutputIsIdenticalUnderADecimalCommaDefaultLocale(@TempDir Path dir) throws Exception {
        // A Mac set to a Romanian or German region runs the jar with a decimal-comma default locale. A "%.3f" number
        // written as "1,250" splits into two CSV columns, and the report can then not read runs.csv back.
        Path root = dir.resolve("res");
        addBufferedRun(root, "results_a", "async", "pinned", 1, sample(30_000, 1, "25.000,157286400,150.00,209715200,200.00"));
        addBufferedRun(root, "results_b", "reactive", "", 1, sample(30_000, 1, "12.500,104857600,100.00,157286400,150.00"));
        Locale ro = Locale.forLanguageTag("ro-RO");
        assertEquals("1,250", String.format(ro, "%.3f", 1.25), "precondition: ro-RO formats with a decimal comma");
        Map<String, String> out = new LinkedHashMap<>();
        Locale saved = Locale.getDefault(), savedFormat = Locale.getDefault(Locale.Category.FORMAT);
        try {
            for (Locale l : List.of(Locale.US, ro)) {
                Locale.setDefault(l);
                Locale.setDefault(Locale.Category.FORMAT, l);
                Path runs = dir.resolve(l.toLanguageTag() + "-runs.csv"), cells = dir.resolve(l.toLanguageTag() + "-cells.csv");
                assertEquals(0, run("ingest", "--results-root", root.toString(), "--out", runs.toString()), l.toString());
                assertEquals(0, run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "50"),
                        l.toString());
                out.put(l.toLanguageTag() + " runs.csv", Files.readString(runs));
                out.put(l.toLanguageTag() + " cells.csv", Files.readString(cells));
            }
        } finally {
            Locale.setDefault(saved);
            Locale.setDefault(Locale.Category.FORMAT, savedFormat);
        }
        assertEquals(out.get("en-US runs.csv"), out.get("ro-RO runs.csv"), "runs.csv does not depend on the JVM locale");
        assertEquals(out.get("en-US cells.csv"), out.get("ro-RO cells.csv"), "cells.csv does not depend on the JVM locale");
        for (String name : List.of("ro-RO runs.csv", "ro-RO cells.csv")) {
            String[] lines = out.get(name).split("\n");
            int cols = lines[0].split(",", -1).length;
            for (int i = 1; i < lines.length; i++) assertEquals(cols, lines[i].split(",", -1).length, name + " row " + i);
        }
        List<Map<String, String>> c = csv(dir.resolve("ro-RO-cells.csv"));
        assertEquals(2, c.size());
        for (Map<String, String> cell : c) {
            assertEquals("123.456", cell.get("ttft_p99_mean"), cell.get("stack") + ": buffered TTFT is the header value");
            Double.parseDouble(cell.get("e2e_p99_mean"));
        }
        Map<String, String> mvc = c.stream().filter(x -> "async".equals(x.get("stack"))).findFirst().orElseThrow();
        assertEquals("150.000", mvc.get("heap_used_max_mb"));
        assertEquals("25.000", mvc.get("cpu_avg"));
    }

    @Test
    void missingHeapSamplesAreUnavailableNotZero(@TempDir Path dir) throws Exception {
        // run_bench.sh writes NaN when a scrape has no jvm_memory_* heap series (never 0 MB)
        Path root = dir.resolve("res");
        addBufferedRun(root, "results_a", "reactive", "", 1, sample(30_000, 1, "25.000,NaN,NaN,NaN,NaN")
                + sample(40_000, 1, "35.000,NaN,NaN,NaN,NaN"));
        addBufferedRun(root, "results_b", "async", "pinned", 1, sample(30_000, 1, "10.000,157286400,150.00,209715200,200.00"));
        addBufferedRun(root, "results_c", "async", "pinned", 2, sample(30_000, 2, "20.000,NaN,NaN,NaN,NaN"));
        Path runs = dir.resolve("runs.csv"), cells = dir.resolve("cells.csv");
        assertEquals(0, run("ingest", "--results-root", root.toString(), "--out", runs.toString()));
        assertEquals(0, run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "50"));
        List<Map<String, String>> c = csv(cells);
        Map<String, String> none = c.stream().filter(x -> "reactive".equals(x.get("stack"))).findFirst().orElseThrow();
        for (String k : List.of("heap_used_avg_mb", "heap_used_max_mb", "heap_committed_avg_mb", "heap_committed_max_mb")) {
            assertEquals("", none.get(k), k + " without any heap sample is unavailable, not 0");
        }
        assertEquals("30.000", none.get("cpu_avg"), "CPU is still reported");
        assertEquals("2", none.get("resource_samples"));
        Map<String, String> mixed = c.stream().filter(x -> "async".equals(x.get("stack"))).findFirst().orElseThrow();
        assertEquals("150.000", mixed.get("heap_used_avg_mb"), "a run without heap samples does not pull the cell mean to 0");
        assertEquals("200.000", mixed.get("heap_committed_avg_mb"));
        assertEquals("15.000", mixed.get("cpu_avg"));
    }

    /** A W1 run with {@code n} streams finishing in main, server counters from {@link PromWindowAndEvidenceTest.Sim}. */
    private static void addServerRun(Path root, String dir, String stack, String arm, int rep, int n, double resPerStreamS,
                                     double workers, java.util.function.Consumer<PromWindowAndEvidenceTest.Sim> tweak) throws Exception {
        TestTree t = new TestTree();
        for (int i = 0; i < n; i++) t.main(1_000L + i * (90_000L / n), 500, "success", "");
        PromWindowAndEvidenceTest.Sim sim = new PromWindowAndEvidenceTest.Sim();
        sim.arm = arm.isEmpty() ? "pinned" : arm;
        sim.completedEnds = new java.util.ArrayList<>(t.successEnds);
        sim.resPerStreamS = resPerStreamS;
        sim.busyWorkers = workers;
        tweak.accept(sim);
        Path d = root.resolve(dir);
        t.write(d, 100, rep, t.summaryJson("W1", stack, 100, arm, "W1." + dir, rep, "camp", n, n, 0, 0, 0), false);
        sim.write(d, 100, rep);
    }

    @Test
    void cellResidencyIsPooledSumOverPooledCountNotAMeanOfRunMeans(@TempDir Path dir) throws Exception {
        Path root = dir.resolve("res");
        addServerRun(root, "a", "async", "pinned", 1, 60, 2.0, 10, x -> { });     // 60 streams x 2 s  = 120 s
        addServerRun(root, "b", "async", "pinned", 2, 20, 10.0, 30, x -> { });    // 20 streams x 10 s = 200 s
        Path runs = dir.resolve("runs.csv"), cells = dir.resolve("cells.csv");
        run("ingest", "--results-root", root.toString(), "--out", runs.toString());
        run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "50");
        Map<String, String> c = csv(cells).get(0);
        assertEquals("ok", c.get("residency_status"));
        assertEquals("80.000", c.get("residency_count_total"));
        assertEquals(4.0, Double.parseDouble(c.get("residency_mean_s")), 1e-6, "(120+200)/80, not (2+10)/2 = 6");
        assertEquals("ok", c.get("srv_term_status"));
        assertEquals("80.000", c.get("srv_term_completed_total"));
        assertEquals("equal", c.get("srv_reconcile_status"));
        assertEquals("stream_terminal.completed", c.get("srv_reconcile_basis"));
        assertEquals("ok", c.get("busy_status"));
        assertEquals("ok", c.get("pool_size_check"));
        assertEquals("400.000", c.get("pool_size_requested"));
        // (10*elapsed_a + 30*elapsed_b) / (elapsed_a + elapsed_b), both spans ~ 99 s: 20 workers; pool 400 => 5 %
        assertEquals(20.0, Double.parseDouble(c.get("mean_occupied_workers")), 1e-6);
        assertEquals(400.0, Double.parseDouble(c.get("pool_size_scraped")), 1e-9);
        assertEquals(0.05, Double.parseDouble(c.get("worker_utilization")), 1e-9);
        assertEquals("handoff".equals(c.get("dispatch_mode")) ? "async-handoff" : "async-pinned", c.get("arm"));
    }

    @Test
    void oneUnavailableRunMakesTheCellAggregateUnavailableInsteadOfPartial(@TempDir Path dir) throws Exception {
        Path root = dir.resolve("res");
        addServerRun(root, "a", "async", "pinned", 1, 60, 2.0, 10, x -> { });
        addServerRun(root, "b", "async", "pinned", 2, 60, 2.0, 10, x -> x.resetAtMs = 50_000);    // JVM restart mid-window
        Path runs = dir.resolve("runs.csv"), cells = dir.resolve("cells.csv");
        run("ingest", "--results-root", root.toString(), "--out", runs.toString());
        run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "50");
        Map<String, String> c = csv(cells).get(0);
        assertTrue(c.get("srv_term_status").startsWith("partial(1/2 ok"), c.get("srv_term_status"));
        assertEquals("", c.get("srv_term_completed_total"), "no half-sum is reported");
        assertEquals("", c.get("residency_mean_s"));
        assertTrue(c.get("residency_status").contains("unavailable-counter-reset"), c.get("residency_status"));
        assertEquals("", c.get("worker_utilization"));
        assertEquals("2", c.get("srv_runs"));
        assertEquals("1", c.get("srv_term_ok_runs"), "the cell says exactly how many runs are valid");
    }

    @Test
    void partialCellRetainsTheValidRunsAndTheirRawArtifacts(@TempDir Path dir) throws Exception {
        Path root = dir.resolve("res");
        addServerRun(root, "a", "async", "pinned", 1, 60, 2.0, 10, x -> { });
        addServerRun(root, "b", "async", "pinned", 2, 60, 2.0, 10, x -> x.resetAtMs = 50_000);
        Path runs = dir.resolve("runs.csv"), cells = dir.resolve("cells.csv");
        run("ingest", "--results-root", root.toString(), "--out", runs.toString());
        run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "50");
        // both runs are still exported, each with its own status; the valid one keeps its server evidence
        List<Map<String, String>> r = csv(runs);
        assertEquals(2, r.size());
        Map<String, String> good = r.stream().filter(x -> "1".equals(x.get("rep"))).findFirst().orElseThrow();
        Map<String, String> reset = r.stream().filter(x -> "2".equals(x.get("rep"))).findFirst().orElseThrow();
        assertEquals("ok", good.get("srv_term_status"));
        assertEquals("60.000", good.get("srv_term_completed"));
        assertEquals("2.000000", good.get("residency_mean_s"));
        assertEquals("unavailable-counter-reset", reset.get("srv_term_status"));
        assertEquals("", reset.get("srv_term_completed"));
        // and the client-side statistics of BOTH runs are unaffected
        assertEquals("60", reset.get("success_count"));
        assertEquals("2", csv(cells).get(0).get("n_runs"));
        // raw artifacts are never removed by ingest/report
        assertTrue(Files.exists(root.resolve("a/100_1_outcomes.jsonl")));
        assertTrue(Files.exists(root.resolve("b/100_2_outcomes.jsonl")));
        assertTrue(Files.exists(root.resolve("b/100_2_prom.csv")));
    }

    @Test
    void cellReconcileReportsExactTotalsAndStaysAdvisoryOnly(@TempDir Path dir) throws Exception {
        Path root = dir.resolve("res");
        addServerRun(root, "a", "async", "pinned", 1, 60, 2.0, 10, x -> { });
        addServerRun(root, "b", "async", "pinned", 2, 60, 2.0, 10, x -> {
            for (int i = 0; i < 3; i++) x.completedEnds.add(TestTree.T0 + 70_000L + i * 400L);   // server +3
        });
        Path runs = dir.resolve("runs.csv"), cells = dir.resolve("cells.csv");
        run("ingest", "--results-root", root.toString(), "--out", runs.toString());
        run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "50");
        Map<String, String> c = csv(cells).get(0);
        assertEquals("123.000", c.get("srv_reconcile_server_total"));
        assertEquals("120.000", c.get("srv_reconcile_client_total"));
        assertEquals("3.000", c.get("srv_reconcile_diff_total"));
        assertEquals("differs", c.get("srv_reconcile_status"));
        assertEquals("all-runs-within-advisory-tolerance", c.get("srv_reconcile_advisory"));
        assertEquals("2", c.get("srv_reconcile_ok_runs"));
    }

    @Test
    void webfluxCellReportsServerTerminalAsUnavailableNotZero(@TempDir Path dir) throws Exception {
        Path root = dir.resolve("res");
        for (int rep = 1; rep <= 2; rep++) {
            TestTree t = new TestTree();
            for (int i = 0; i < 40; i++) t.main(1_000L + i * 2_000L, 500, "success", "");
            Path d = root.resolve("r" + rep);
            t.write(d, 100, rep, t.summaryJson("W1", "reactive", 100, "", "R" + rep, rep, "camp", 40, 40, 0, 0, 0), false);
            new TestTree.PromFile("reactive_in_flight", "ai_e2e_success_count")
                    .scrapes(-3_000, 103_000, 1_000, off -> new double[]{50, t.successEnds.stream().filter(x -> x <= TestTree.T0 + off).count()})
                    .write(d, 100, rep);
        }
        Path runs = dir.resolve("runs.csv"), cells = dir.resolve("cells.csv");
        run("ingest", "--results-root", root.toString(), "--out", runs.toString());
        run("report", "--runs-csv", runs.toString(), "--out", cells.toString(), "--bootstrap-samples", "50");
        Map<String, String> c = csv(cells).get(0);
        assertEquals("unavailable-reactive", c.get("srv_term_status"));
        assertEquals("", c.get("srv_term_completed_total"));
        assertEquals("unavailable-reactive", c.get("busy_status"));
        assertEquals("equal", c.get("srv_reconcile_status"));
        assertEquals("ai_e2e.success", c.get("srv_reconcile_basis"));
        assertEquals("reactive", c.get("arm"));
    }
}
