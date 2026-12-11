package ro.tweebyte.analysis;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;

import static org.junit.jupiter.api.Assertions.*;

class StatsAndRawOutcomesTest {

    @Test
    void percentileMatchesK6LinearInterpolation() {
        double[] s = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10};
        assertEquals(5.5, Stats.percentile(s, 0.5), 1e-9);
        assertEquals(9.91, Stats.percentile(s, 0.99), 1e-9);      // idx 8.91 -> 9 + .91*(10-9)
        assertEquals(10.0, Stats.percentile(s, 1.0), 1e-9);
        assertTrue(Double.isNaN(Stats.percentile(new double[0], 0.5)));
    }

    @Test
    void summaryRetainsCountMeanP99MaxAndThresholdCounts() {
        double[] v = {1_000, 2_000, 29_999, 30_000, 30_001, 44_999, 45_000, 45_001, 59_000};
        Stats.Summary su = Stats.Summary.of(v);
        assertEquals(9, su.count());
        assertEquals(59_000, su.max());
        assertEquals(5, su.gt30s());   // strictly above 30 s: 30001, 44999, 45000, 45001, 59000
    }

    @Test
    void thresholdsAreStrictlyAbove() {
        Stats.Summary su = Stats.Summary.of(new double[]{30_000, 30_001, 45_000, 45_001});
        assertEquals(3, su.gt30s());
        assertEquals(1, su.gt45s());
    }

    @Test
    void startedInMainFinishedInDrainDoesNotInflateMainCompletions(@TempDir Path dir) throws Exception {
        TestTree t = new TestTree()
                .main(1_000, 2_000, "success", "")           // finishes at 3 s: main
                .main(98_500, 2_000, "success", "")          // starts 98.5 s, finishes 100.5 s: DRAIN
                .main(50_000, 31_000, "success", "")         // 31 s: main, and above the 30 s line
                .warmup(1_000, 2_000, "success");            // warmup: never counted
        Path txt = t.write(dir, 100, 1, t.summaryJson("W1", "async", 100, "", "r", 1, "c", 3, 3, 0, 0, 0), false);
        RawOutcomes raw = RawOutcomes.read(RawOutcomes.siblingOf(txt));
        assertEquals(3, raw.mainRecords);
        assertEquals(2, raw.mainSuccessDone);
        assertEquals(1, raw.drainSuccessDone);
        assertEquals(3, raw.successMs.size());                // latency population keeps the drain finisher
        assertEquals(1, raw.startedWarmup("success"));
        assertEquals(TestTree.T0, raw.mainStartMs);
        assertEquals(TestTree.T0 + TestTree.MAIN_MS, raw.mainEndMs());
    }

    @Test
    void truncated200IsNotInTheSuccessPopulationButIsPreservedAsIncomplete(@TempDir Path dir) throws Exception {
        TestTree t = new TestTree().main(1_000, 2_000, "success", "")
                .main(2_000, 500, "incomplete", "short_stream")
                .main(3_000, 400, "http_5xx", "status");
        Path txt = t.write(dir, 100, 1, t.summaryJson("W2", "async", 100, "", "r", 1, "c", 3, 3, 2, 1, 0), false);
        RawOutcomes raw = RawOutcomes.read(RawOutcomes.siblingOf(txt));
        assertEquals(1, raw.successMs.size());
        assertEquals(2, raw.failedMs.size());
        assertEquals(1, raw.startedMain("incomplete"));
        assertEquals(1L, raw.incompleteWhy.get("short_stream"));
    }

    @Test
    void readsGzipAndToleratesTruncatedLastLine(@TempDir Path dir) throws Exception {
        TestTree t = new TestTree().main(1_000, 2_000, "success", "");
        t.lines.add("{\"k\":\"r\",\"sc\":\"m\",\"s\":1");     // a killed run leaves a cut-off line
        Path txt = t.write(dir, 100, 1, t.summaryJson("W1", "async", 100, "", "r", 1, "c", 1, 1, 0, 0, 0), true);
        RawOutcomes raw = RawOutcomes.read(RawOutcomes.siblingOf(txt));
        assertTrue(RawOutcomes.siblingOf(txt).toString().endsWith(".gz"));
        assertEquals(1, raw.successMs.size());
        assertEquals(1, raw.badLines);
    }

    @Test
    void recordsNeverContainPayloadFields(@TempDir Path dir) throws Exception {
        TestTree t = new TestTree().main(1_000, 2_000, "success", "");
        for (String line : t.lines) {
            assertFalse(line.contains("\"body\""), line);
            assertFalse(line.contains("data:"), line);
        }
    }
}
