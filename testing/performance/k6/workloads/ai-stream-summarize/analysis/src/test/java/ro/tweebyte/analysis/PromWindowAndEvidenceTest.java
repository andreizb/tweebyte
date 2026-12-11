package ro.tweebyte.analysis;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Server evidence from the final MVC metric contract:
 * tweebyte_stream_terminal_total / tweebyte_stream_worker_residency_seconds_{count,sum} /
 * tweebyte_pool_worker_busy_seconds_total, windowed on the main window and reconciled with the client.
 */
class PromWindowAndEvidenceTest {
    static final long T0 = TestTree.T0;
    static final long MAIN = TestTree.MAIN_MS;

    /** Describes the server's side of a run; counters are driven by event times so boundaries are real. */
    static final class Sim {
        String wl = "w1", arm = "pinned";
        List<Long> completedEnds = new ArrayList<>();
        List<Long> rejectedEnds = new ArrayList<>();
        List<Long> failedEnds = new ArrayList<>();
        double resPerStreamS = 2.0;       // worker residency of each COMPLETED stream
        double busyWorkers = 10.0;        // mean occupied workers
        double poolMax = 400;
        long resetAtMs = Long.MIN_VALUE;  // counters restart from 0 at this offset (JVM restart)
        Set<String> blank = Set.of();     // columns the backend does not emit
        long fromMs = -3_000, toMs = 103_000, stepMs = 1_000;
        long bigTasks = 5_000_000;

        String c(String outcome) { return "term_" + wl + "_" + arm + "_" + outcome; }
        String rc(String x) { return "res_" + wl + "_" + arm + "_completed_" + x; }

        void write(Path dir, int rps, int rep) throws Exception {
            String other = arm.equals("pinned") ? "handoff" : "pinned";
            String[] cols = {"pool_max_size", "worker_busy_s", "tasks_completed", c("completed"), c("failed"), c("cancelled"), c("rejected"),
                    "term_" + (wl.equals("w0") ? "w2" : "w0") + "_" + arm + "_completed", "term_" + wl + "_" + other + "_completed",
                    rc("count"), rc("sum_s"), "ai_e2e_success_count", "rejections_total"};
            TestTree.PromFile f = new TestTree.PromFile(cols);
            f.scrapes(fromMs, toMs, stepMs, off -> {
                long t = T0 + off;
                long since = resetAtMs == Long.MIN_VALUE || off < resetAtMs ? Long.MIN_VALUE : T0 + resetAtMs;
                java.util.function.Function<List<Long>, Double> cum = l -> l.stream().filter(x -> x <= t && x > since).count() * 1.0;
                double done = cum.apply(completedEnds);
                double busyBase = busyWorkers * Math.max(0, (t - (T0 + fromMs)) / 1000.0);
                double[] v = {poolMax, since == Long.MIN_VALUE ? busyBase : busyWorkers * Math.max(0, (t - since) / 1000.0),
                        bigTasks + off, done, cum.apply(failedEnds), 0, cum.apply(rejectedEnds),
                        777_000, 888_000, done, done * resPerStreamS, done, 0};
                for (int i = 0; i < cols.length; i++) if (blank.contains(cols[i])) v[i] = Double.NaN;
                return v;
            });
            f.write(dir, rps, rep);
        }
    }

    private static String sum(TestTree t, String wl, String stack, String dispatch, int attempted, int recorded, int errors, int inc) {
        return t.summaryJson(wl, stack, 100, dispatch, "r", 1, "c", attempted, recorded, errors, inc, 0);
    }

    private RunEvidence evidence(Path txt, String workload) throws Exception {
        String content = Files.readString(txt);
        return EvidenceBuilder.build(txt, new ObjectMapper().readTree(content.substring(content.indexOf('{'))), workload, 100);
    }

    /** n clients finish in main at 1 s spacing; extra finish in drain; returns the run's evidence. */
    private RunEvidence run(Path dir, String wl, String stack, String arm, String transport, int inMain, int inDrain, Sim sim) throws Exception {
        TestTree t = new TestTree();
        t.transport = transport;
        for (int i = 0; i < inMain; i++) t.main(1_000L + i * 1_000L, 500, "success", "");     // ends 1.5 s, 2.5 s, ...
        for (int i = 0; i < inDrain; i++) t.main(100_000L + i * 200L, 500, "success", "");    // ends > main end: DRAIN
        sim.completedEnds = new ArrayList<>(t.successEnds);
        Path txt = t.write(dir, 100, 1, sum(t, wl, stack, arm, inMain + inDrain, inMain + inDrain, 0, 0), false);
        sim.write(dir, 100, 1);
        return evidence(txt, wl);
    }

    // ---------------------------------------------------------------- PromWindow primitives

    @Test
    void deltaStatusesOkMissingResetAndFailedScrapesAreSkipped(@TempDir Path dir) throws Exception {
        new TestTree.PromFile("a", "b", "c")
                .row(-2_000, 10, 5, Double.NaN).row(0, 20, 6, Double.NaN).row(1_000, Double.NaN, Double.NaN, Double.NaN)   // failed scrape
                .row(2_000, 40, 7, Double.NaN).row(MAIN, 60, 1, Double.NaN).row(MAIN + 1_000, 70, 2, Double.NaN).write(dir, 1, 1);
        PromWindow w = PromWindow.read(dir.resolve("1_1_prom.csv"));
        PromWindow.Span s = w.span(T0, T0 + MAIN);
        assertEquals(T0, s.startMs());
        assertEquals(T0 + MAIN, s.endMs());
        assertEquals(40.0, w.delta("a", s).value(), 1e-9);                       // 60 - 20; the all-blank scrape neither ends nor breaks it
        assertEquals("counter-reset", w.delta("b", s).status());                 // 6,7,1: a decrease inside the span
        assertEquals("missing", w.delta("c", s).status());                       // never emitted
        assertEquals("missing", w.delta("nope", s).status());                    // no such column
        assertNull(w.delta("b", s).value());
    }

    @Test
    void resetIsDetectedEvenWhenTheCounterClimbsBackAboveItsOldValue(@TempDir Path dir) throws Exception {
        new TestTree.PromFile("a").row(0, 100).row(10_000, 160).row(20_000, 5).row(60_000, 400).row(MAIN, 900).write(dir, 1, 1);
        PromWindow w = PromWindow.read(dir.resolve("1_1_prom.csv"));
        assertEquals("counter-reset", w.delta("a", w.span(T0, T0 + MAIN)).status(), "900-100 would be a plausible but WRONG delta");
    }

    @Test
    void spanNeverWidensPastTheMainWindow(@TempDir Path dir) throws Exception {
        new TestTree.PromFile("a").row(-500, 0).row(400, 1).row(99_700, 90).row(100_300, 99).write(dir, 1, 1);
        PromWindow w = PromWindow.read(dir.resolve("1_1_prom.csv"));
        PromWindow.Span s = w.span(T0, T0 + MAIN);
        assertEquals(T0 + 400, s.startMs());       // first scrape AT/AFTER start (not the one before it)
        assertEquals(T0 + 99_700, s.endMs());      // last scrape AT/BEFORE end (not the one after it)
        assertEquals(89.0, w.delta("a", s).value(), 1e-9);
        assertNull(w.span(T0 + 200_000, T0 + 300_000), "no scrapes inside the window");
    }

    @Test
    void legacyPromWithoutTimestampsCannotBeWindowed(@TempDir Path dir) throws Exception {
        Files.writeString(dir.resolve("1_1_prom.csv"), "t_secs,rejections_total\n0,1\n1,9\n");
        assertNull(PromWindow.read(dir.resolve("1_1_prom.csv")));
    }

    // ---------------------------------------------------------------- matching labels

    @Test
    void onlyThisRunsWorkloadArmAndOutcomeAreUsed(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        RunEvidence ev = run(dir, "W1", "async", "pinned", "sse", 90, 0, sim);
        assertEquals("ok", ev.termStatus());
        assertEquals(90.0, ev.termCompleted(), 1e-9, "w1/pinned/completed only; w0 and handoff distractors are 777000/888000");
        assertEquals(0.0, ev.termFailed(), 1e-9);
        assertEquals(0.0, ev.termRejected(), 1e-9);
        assertEquals(90.0, ev.residencyCount(), 1e-9);
        assertEquals(2.0, ev.residencyMeanS(), 1e-9);
    }

    @Test
    void handoffRunReadsHandoffSeries(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        sim.arm = "handoff";
        sim.resPerStreamS = 0.05;
        RunEvidence ev = run(dir, "W1", "async", "handoff", "sse", 50, 0, sim);
        assertEquals(50.0, ev.termCompleted(), 1e-9);
        assertEquals(0.05, ev.residencyMeanS(), 1e-9);
    }

    @Test
    void workloadW0AndW2UseTheirOwnLabels(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        sim.wl = "w0";
        RunEvidence w0 = run(dir.resolve("a"), "W0", "async", "pinned", "sse", 40, 0, sim);
        assertEquals(40.0, w0.termCompleted(), 1e-9);
        assertEquals("equal", w0.reconcileStatus());
        assertEquals("stream_terminal.completed", w0.reconcileBasis(), "W0 has a server terminal count on MVC now");
    }

    // ---------------------------------------------------------------- residency

    @Test
    void residencyIsDeltaSumOverDeltaCountOfTheWindowNotTheCumulativeRatio(@TempDir Path dir) throws Exception {
        // 100 streams BEFORE the window at 10 s each, then 60 inside at 2 s each: window mean must be 2, not ~5.75
        TestTree t = new TestTree();
        for (int i = 0; i < 60; i++) t.main(1_000L + i * 1_000L, 500, "success", "");
        Path txt = t.write(dir, 100, 1, sum(t, "W1", "async", "pinned", 60, 60, 0, 0), false);
        String[] cols = {"pool_max_size", "worker_busy_s", "term_w1_pinned_completed", "res_w1_pinned_completed_count", "res_w1_pinned_completed_sum_s"};
        TestTree.PromFile f = new TestTree.PromFile(cols);
        f.scrapes(-3_000, 103_000, 1_000, off -> {
            double in = t.successEnds.stream().filter(x -> x <= T0 + off).count();
            return new double[]{400, off / 100.0, 100 + in, 100 + in, 1000.0 + in * 2.0};
        });
        f.write(dir, 100, 1);
        RunEvidence ev = evidence(txt, "W1");
        assertEquals(2.0, ev.residencyMeanS(), 1e-9);
        assertEquals(60.0, ev.residencyCount(), 1e-9);
        assertEquals(60.0, ev.termCompleted(), 1e-9);
    }

    @Test
    void zeroCompletedStreamsInTheWindowIsExplicitNotZeroOrNaN(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        RunEvidence ev = run(dir, "W1", "async", "pinned", "sse", 0, 0, sim);
        assertEquals("ok", ev.termStatus());
        assertEquals(0.0, ev.termCompleted(), 1e-9, "zero completed terminals is a real, valid 0");
        assertEquals("unavailable-zero-completed", ev.residencyStatus());
        assertNull(ev.residencyMeanS());
    }

    @Test
    void missingContractSeriesAreUnavailableNotZero(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        sim.blank = Set.of(sim.c("completed"), sim.c("failed"), sim.c("cancelled"), sim.c("rejected"),
                sim.rc("count"), sim.rc("sum_s"), "worker_busy_s");
        RunEvidence ev = run(dir, "W1", "async", "pinned", "sse", 30, 0, sim);
        assertEquals("unavailable-missing", ev.termStatus());
        assertNull(ev.termCompleted());
        assertEquals("unavailable-missing", ev.residencyStatus());
        assertNull(ev.residencyMeanS());
        assertEquals("unavailable-missing", ev.busyStatus());
        assertNull(ev.meanOccupiedWorkers());
        assertEquals("ai_e2e.success", ev.reconcileBasis(), "falls back to the pre-existing e2e series, labelled as such");
    }

    @Test
    void counterResetInsideTheWindowIsUnavailableNotAGuess(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        sim.resetAtMs = 50_000;     // JVM restarted mid-window: every counter restarts from 0
        RunEvidence ev = run(dir, "W1", "async", "pinned", "sse", 90, 0, sim);
        assertEquals("unavailable-counter-reset", ev.termStatus());
        assertNull(ev.termCompleted());
        assertEquals("unavailable-counter-reset", ev.residencyStatus());
        assertNull(ev.residencyMeanS());
        assertEquals("unavailable-counter-reset", ev.busyStatus());
        assertNotEquals("ok", ev.reconcileStatus());
    }

    // ---------------------------------------------------------------- main/drain boundary

    @Test
    void terminalsAfterMainEndAreDrainAndNeverCountedIntoTheMainWindow(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        RunEvidence ev = run(dir, "W1", "async", "pinned", "sse", 90, 10, sim);    // 10 streams finish after main closes
        assertEquals(90, ev.mainSuccessDone());
        assertEquals(10, ev.drainSuccessDone());
        assertEquals(90.0, ev.termCompleted(), 1e-9, "a naive whole-file delta would say 100");
        assertEquals(90L, ev.clientSuccessInSpan());
        assertEquals(0.0, ev.reconcileDiff(), 1e-9);
        assertEquals("equal", ev.reconcileStatus());
        assertEquals(0.9, ev.successCompletionRps(), 1e-9);
    }

    @Test
    void clientAndServerAreCountedOverTheSameScrapeSpanWhenTheScrapeIsMisaligned(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        sim.fromMs = -2_400;   // scrapes at ..., +0.6 s, +1.6 s, ... so the span is [T0+600, T0+99600]
        RunEvidence ev = run(dir, "W1", "async", "pinned", "sse", 95, 0, sim);
        assertEquals(T0 + 600, ev.spanStartMs());
        assertEquals(T0 + 99_600, ev.spanEndMs());
        assertEquals(ev.clientSuccessInSpan().doubleValue(), ev.termCompleted(), 1e-9);
        assertEquals("equal", ev.reconcileStatus());
        assertEquals(99.0, ev.spanElapsedS(), 1e-9);
    }

    // ---------------------------------------------------------------- handoff: rejected after 200

    @Test
    void writeRejectedAfter200IsServerRejectedAndClientIncomplete(@TempDir Path dir) throws Exception {
        TestTree t = new TestTree();
        for (int i = 0; i < 50; i++) t.main(1_000L + i * 1_000L, 500, "success", "");
        for (int i = 0; i < 30; i++) t.main(60_000L + i * 1_000L, 800, "incomplete", "short_stream");   // 200 then a short stream
        Sim sim = new Sim();
        sim.arm = "handoff";
        sim.completedEnds = new ArrayList<>(t.successEnds);
        for (int i = 0; i < 30; i++) sim.rejectedEnds.add(T0 + 60_000L + i * 1_000L + 800);
        Path txt = t.write(dir, 100, 1, sum(t, "W2", "async", "handoff", 80, 80, 30, 30), false);
        sim.wl = "w2";
        sim.write(dir, 100, 1);
        RunEvidence ev = evidence(txt, "W2");
        assertEquals(50.0, ev.termCompleted(), 1e-9);
        assertEquals(30.0, ev.termRejected(), 1e-9);
        assertEquals(50L, ev.clientSuccessInSpan());
        assertEquals(30L, ev.clientIncompleteInSpan());
        assertEquals("equal", ev.reconcileStatus(), "server completed == client validated: the books balance");
    }

    @Test
    void serverCompletedExceedingClientValidatedIsAMismatch(@TempDir Path dir) throws Exception {
        // server says "completed" (it called complete()) for streams the client saw truncated
        TestTree t = new TestTree();
        for (int i = 0; i < 50; i++) t.main(1_000L + i * 1_000L, 500, "success", "");
        for (int i = 0; i < 40; i++) t.main(60_000L + i * 1_000L, 800, "incomplete", "short_stream");
        Sim sim = new Sim();
        sim.completedEnds = new ArrayList<>(t.successEnds);
        for (int i = 0; i < 40; i++) sim.completedEnds.add(T0 + 60_000L + i * 1_000L + 800);
        Path txt = t.write(dir, 100, 1, sum(t, "W1", "async", "pinned", 90, 90, 40, 40), false);
        sim.write(dir, 100, 1);
        RunEvidence ev = evidence(txt, "W1");
        assertEquals(40.0, ev.reconcileDiff(), 1e-9);
        assertEquals("differs", ev.reconcileStatus());
    }

    // ---------------------------------------------------------------- busy seconds

    @Test
    void busySecondsGiveMeanOccupiedWorkersAndUtilizationNotResidency(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        sim.busyWorkers = 8.0;
        sim.poolMax = 400;
        RunEvidence ev = run(dir, "W1", "async", "pinned", "sse", 90, 0, sim);
        assertEquals("ok", ev.busyStatus());
        assertEquals(8.0, ev.meanOccupiedWorkers(), 1e-9);
        assertEquals(8.0 * ev.spanElapsedS(), ev.busyDeltaS(), 1e-6);
        assertEquals(400.0, ev.poolSizeScraped(), 1e-9);
        assertEquals(8.0 / 400.0, ev.utilization(), 1e-12);
        // residency comes ONLY from the stream summary: busy / completed would be 8*100/90 = 8.9 s here
        assertEquals(2.0, ev.residencyMeanS(), 1e-9);
    }

    @Test
    void executorTasksCompletedIsNeverReadAsThroughput(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        sim.bigTasks = 999_999_999L;
        RunEvidence ev = run(dir, "W1", "async", "pinned", "sse", 20, 0, sim);
        assertEquals(20.0, ev.termCompleted(), 1e-9);
        assertEquals(20L, ev.mainSuccessDone());
        assertEquals("equal", ev.reconcileStatus());
        for (var f : RunEvidence.COLUMNS) assertFalse(f.contains("tasks"), "no evidence column derives from tasks_completed: " + f);
    }

    @Test
    void missingPoolSizeLeavesUtilizationUnavailableButKeepsOccupiedWorkers(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        sim.blank = Set.of("pool_max_size");
        RunEvidence ev = run(dir, "W1", "async", "pinned", "sse", 10, 0, sim);
        assertEquals("ok", ev.busyStatus());
        assertNotNull(ev.meanOccupiedWorkers());
        assertNull(ev.utilization());
        assertTrue(ev.notes().contains("utilization-unavailable"));
    }

    // ---------------------------------------------------------------- stacks and endpoints that do not emit the series

    @Test
    void webfluxIsNotRequiredToEmitMvcSeriesAndReportsWhatIsUnavailable(@TempDir Path dir) throws Exception {
        TestTree t = new TestTree();
        for (int i = 0; i < 60; i++) t.main(1_000L + i * 1_000L, 500, "success", "");
        Path txt = t.write(dir, 100, 1, sum(t, "W1", "reactive", "", 60, 60, 0, 0), false);
        new TestTree.PromFile("reactive_in_flight", "ai_e2e_success_count", "pool_max_size")
                .scrapes(-3_000, 103_000, 1_000, off -> new double[]{64, t.successEnds.stream().filter(x -> x <= T0 + off).count(), Double.NaN})
                .write(dir, 100, 1);
        RunEvidence ev = evidence(txt, "W1");
        assertEquals("unavailable-reactive", ev.termStatus());
        assertEquals("unavailable-reactive", ev.residencyStatus());
        assertEquals("unavailable-reactive", ev.busyStatus());
        assertNull(ev.termCompleted());
        assertNull(ev.utilization());
        assertEquals("ai_e2e.success", ev.reconcileBasis(), "existing verified series, not an invented reactive terminal count");
        assertEquals("equal", ev.reconcileStatus());
    }

    @Test
    void webfluxW0HasNoServerTerminalEvidenceAtAll(@TempDir Path dir) throws Exception {
        TestTree t = new TestTree();
        for (int i = 0; i < 30; i++) t.main(1_000L + i * 1_000L, 500, "success", "");
        Path txt = t.write(dir, 100, 1, sum(t, "W0", "reactive", "", 30, 30, 0, 0), false);
        new TestTree.PromFile("reactive_in_flight").scrapes(-3_000, 103_000, 1_000, off -> new double[]{12}).write(dir, 100, 1);
        RunEvidence ev = evidence(txt, "W0");
        assertEquals("unavailable-reactive-w0", ev.reconcileStatus());
        assertNull(ev.reconcileDiff());
    }

    @Test
    void bufferedIsUntrackedByTheStreamTrackerButStillReconcilesOnE2e(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        RunEvidence ev = run(dir, "W1", "async", "pinned", "buffered", 40, 0, sim);
        assertEquals("unavailable-buffered", ev.termStatus());
        assertEquals("unavailable-buffered", ev.residencyStatus());
        assertNull(ev.termCompleted());
        assertEquals("ok", ev.busyStatus(), "buffered tasks still run on the pool, so pool-wide busy time exists");
        assertEquals("ai_e2e.success", ev.reconcileBasis());
        assertEquals("equal", ev.reconcileStatus());
    }

    @Test
    void asyncRunWithoutARecordedDispatchModeCannotSelectAnArmSeries(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        RunEvidence ev = run(dir, "W1", "async", "", "sse", 20, 0, sim);
        assertEquals("unavailable-no-dispatch-mode", ev.termStatus());
        assertEquals("unavailable-no-dispatch-mode", ev.residencyStatus());
        assertEquals("ok", ev.busyStatus());
    }

    @Test
    void sparseScrapesRefuseServerEvidence(@TempDir Path dir) throws Exception {
        Sim sim = new Sim();
        sim.stepMs = 30_000;    // a poller that died: one scrape every 30 s
        RunEvidence ev = run(dir, "W1", "async", "pinned", "sse", 50, 0, sim);
        assertTrue(ev.termStatus().startsWith("unavailable-sparse-prom"), ev.termStatus());
        assertTrue(ev.busyStatus().startsWith("unavailable-sparse-prom"), ev.busyStatus());
        assertTrue(ev.reconcileStatus().startsWith("unavailable"), ev.reconcileStatus());
    }

    // ---------------------------------------------------------------- decisions: exact counts, advisory tolerance, pool check

    @Test
    void reconcileReportsExactServerAndClientCountsAndTheirDifference(@TempDir Path dir) throws Exception {
        TestTree t = new TestTree();
        for (int i = 0; i < 50; i++) t.main(1_000L + i * 1_000L, 500, "success", "");
        Sim sim = new Sim();
        sim.completedEnds = new ArrayList<>(t.successEnds);
        for (int i = 0; i < 2; i++) sim.completedEnds.add(T0 + 70_000L + i * 1_000L);   // server counted 2 more than the client validated
        Path txt = t.write(dir, 100, 1, sum(t, "W1", "async", "pinned", 50, 50, 0, 0), false);
        sim.write(dir, 100, 1);
        RunEvidence ev = evidence(txt, "W1");
        assertEquals(52.0, ev.reconcileServer(), 1e-9);
        assertEquals(50.0, ev.reconcileClient(), 1e-9);
        assertEquals(2.0, ev.reconcileDiff(), 1e-9);
        assertEquals("differs", ev.reconcileStatus(), "any non-zero difference is reported as a difference");
        assertTrue(ev.reconcileAdvisory().startsWith("within-advisory-tolerance"), "2 is inside the advisory floor; that is information only");
    }

    @Test
    void theAdvisoryToleranceNeverChangesTheStatusOrTurnsADifferenceIntoAPass(@TempDir Path dir) throws Exception {
        for (int extra : new int[]{0, 1, 4, 5, 6, 40}) {
            TestTree t = new TestTree();
            for (int i = 0; i < 50; i++) t.main(1_000L + i * 1_000L, 500, "success", "");
            Sim sim = new Sim();
            sim.completedEnds = new ArrayList<>(t.successEnds);
            for (int i = 0; i < extra; i++) sim.completedEnds.add(T0 + 70_000L + i * 500L);
            Path d = dir.resolve("x" + extra);
            Path txt = t.write(d, 100, 1, sum(t, "W1", "async", "pinned", 50, 50, 0, 0), false);
            sim.write(d, 100, 1);
            RunEvidence ev = evidence(txt, "W1");
            assertEquals(extra == 0 ? "equal" : "differs", ev.reconcileStatus(), "extra=" + extra);
            assertEquals((double) extra, ev.reconcileDiff(), 1e-9);
            assertNotNull(ev.reconcileAdvisory());
        }
        assertFalse(java.util.Arrays.asList(RunEvidence.COLUMNS.toArray()).contains("MISMATCH"));
    }

    @Test
    void poolSizeIsCheckedAgainstTheRequestedPoolAndUtilizationIsAFraction(@TempDir Path dir) throws Exception {
        Sim ok = new Sim();
        ok.busyWorkers = 100;
        RunEvidence a = run(dir.resolve("a"), "W1", "async", "pinned", "sse", 30, 0, ok);     // tag "400", scraped 400
        assertEquals("ok", a.poolSizeCheck());
        assertEquals(400.0, a.poolSizeRequested(), 1e-9);
        assertEquals(0.25, a.utilization(), 1e-12, "a FRACTION of configured capacity, not a percentage");

        Sim off = new Sim();
        off.poolMax = 200;                 // JVM came up with T=200 although 400 was requested
        off.busyWorkers = 100;
        RunEvidence b = run(dir.resolve("b"), "W1", "async", "pinned", "sse", 30, 0, off);
        assertTrue(b.poolSizeCheck().startsWith("MISMATCH(scraped=200;requested=400)"), b.poolSizeCheck());
        assertEquals(0.5, b.utilization(), 1e-12, "utilization still uses the scraped configured capacity");
        assertTrue(b.notes().contains("pool-size-MISMATCH"));

        Sim none = new Sim();
        none.blank = Set.of("pool_max_size");
        RunEvidence c = run(dir.resolve("c"), "W1", "async", "pinned", "sse", 30, 0, none);
        assertEquals("unavailable-no-scraped-size", c.poolSizeCheck());
        assertNull(c.utilization());
    }
}
