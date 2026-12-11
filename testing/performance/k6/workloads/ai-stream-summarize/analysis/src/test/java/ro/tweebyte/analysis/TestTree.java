package ro.tweebyte.analysis;

import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.zip.GZIPOutputStream;

/** Builds synthetic k6 result directories (summary .txt + raw outcomes + prom.csv) for tests. */
final class TestTree {
    static final long T0 = 1_800_000_000_000L;       // main window start (epoch ms)
    static final long MAIN_MS = 100_000;             // 100 s main window

    final List<String> lines = new ArrayList<>();
    long mainSuccessDone, drainSuccessDone;
    String transport = "sse";
    /** Client FINISH times (epoch ms) of validated successes: the server terminal series is derived from them. */
    final List<Long> successEnds = new ArrayList<>();

    TestTree() {
        lines.add("{\"k\":\"w\",\"sc\":\"w\",\"t0\":" + (T0 - 140_000) + ",\"dur_ms\":100000,\"ramp_s\":20,\"warm_s\":60,\"grace_s\":60}");
        lines.add("{\"k\":\"w\",\"sc\":\"m\",\"t0\":" + T0 + ",\"dur_ms\":" + MAIN_MS + ",\"ramp_s\":20,\"warm_s\":60,\"grace_s\":60}");
    }

    /** A main-scenario request: start offset and duration in ms relative to T0. */
    TestTree main(long startOff, long durMs, String outcome, String why) {
        long s = T0 + startOff, e = s + durMs;
        String cp = e <= T0 + MAIN_MS ? "m" : "d";
        if ("success".equals(outcome)) { if (cp.equals("m")) mainSuccessDone++; else drainSuccessDone++; successEnds.add(e); }
        lines.add("{\"k\":\"r\",\"sc\":\"m\",\"s\":" + s + ",\"e\":" + e + ",\"d\":" + durMs + ",\"st\":200,\"o\":\"" + outcome
                + "\",\"w\":\"" + why + "\",\"bs\":\"event-count\",\"ev\":151,\"tk\":150,\"tl\":1,\"ti\":75,\"cp\":\"" + cp
                + "\",\"ttft\":150,\"by\":2000,\"ec\":0}");
        return this;
    }

    TestTree warmup(long startOff, long durMs, String outcome) {
        long s = T0 - 100_000 + startOff;
        lines.add("{\"k\":\"r\",\"sc\":\"w\",\"s\":" + s + ",\"e\":" + (s + durMs) + ",\"d\":" + durMs + ",\"st\":200,\"o\":\"" + outcome
                + "\",\"w\":\"\",\"bs\":\"\",\"ev\":151,\"tk\":150,\"tl\":1,\"ti\":75,\"cp\":\"w\",\"ttft\":1,\"by\":1,\"ec\":0}");
        return this;
    }

    String summaryJson(String workload, String stack, int rps, String dispatch, String runId, int rep, String campaign,
                       int attempted, int recorded, int errors, int incomplete, int eof) {
        return "{\n \"schema\": 2, \"workload\": \"" + workload + "\", \"workload_variant\": \"" + workload + "\", \"transport\": \"" + transport + "\","
                + " \"cancel_rate\": 0, \"target_rps\": " + rps + ", \"mock_tokens\": 150, \"mock_itl_ms\": 11,"
                + " \"tokens_per_response\": 150, \"prompt_variant\": \"canonical\", \"ai_backend\": \"mock\","
                + " \"prompt_chars\": 100, \"prompt_approx_tokens\": 25, \"pool_size\": \"400\", \"stack\": \"" + stack + "\","
                + " \"dispatch_mode\": \"" + dispatch + "\", \"run_id\": \"" + runId + "\", \"rep\": \"" + rep + "\","
                + " \"reject_policy\": \"abort\", \"calibration_tag\": \"t\", \"campaign\": \"" + campaign + "\","
                + " \"phase_secs\": {\"ramp\": 20, \"warmup\": 60, \"graceful_stop\": 60, \"main\": 100, \"main_start_offset\": 140},"
                + " \"requests\": " + recorded + ", \"errors\": " + errors + ", \"cancels\": 0, \"dropped\": 0,"
                + " \"attempted_main\": " + attempted + ", \"interrupted_main\": " + (attempted - recorded) + ","
                + " \"main_done\": 0, \"main_success_done\": 0, \"drain_done\": 0, \"drain_success_done\": 0,"
                + " \"outcomes\": {}, \"errors_by_type\": {\"http_4xx\":0,\"http_5xx\":0,\"dial_timeout\":0,\"req_timeout\":0,\"addr_unavail\":0,"
                + "\"conn_reset\":0,\"conn_refused\":0,\"eof\":" + eof + ",\"lgen\":0,\"other\":0,\"incomplete\":" + incomplete + "},"
                + " \"success\": {\"count\": 0}, \"ttft_ms\": {}, \"e2e_ms\": {\"p50\": 1, \"p95\": 1, \"p99\": 1, \"p999\": 1},"
                + " \"e2e_failed_ms\": {\"count\": " + errors + "}\n}\n";
    }

    /** Write <dir>/<c>_<i>.txt + outcomes (+ optional gzip) and validation sidecar. Returns the .txt path. */
    Path write(Path dir, int rps, int rep, String summary, boolean gzip) throws IOException {
        Files.createDirectories(dir);
        Path txt = dir.resolve(rps + "_" + rep + ".txt");
        Files.writeString(txt, "READY\n" + summary);
        Files.writeString(dir.resolve(rps + "_" + rep + "_validation.txt"), "cell_status=OK\n");
        String body = String.join("\n", lines) + "\n";
        if (gzip) {
            try (OutputStream o = new GZIPOutputStream(Files.newOutputStream(dir.resolve(rps + "_" + rep + "_outcomes.jsonl.gz")))) {
                o.write(body.getBytes(StandardCharsets.UTF_8));
            }
        } else {
            Files.writeString(dir.resolve(rps + "_" + rep + "_outcomes.jsonl"), body);
        }
        return txt;
    }

    static void prom(Path dir, int rps, int rep, String... rows) throws IOException {
        Files.writeString(dir.resolve(rps + "_" + rep + "_prom.csv"),
                "t_secs,rejections_total,ai_e2e_success_count,ai_e2e_error_count,ai_e2e_cancel_count,tasks_completed,worker_residency_sum_s,worker_residency_count,ts_ms\n"
                        + String.join("\n", rows) + "\n");
    }

    /**
     * Builds a prom.csv with named columns. {@code Double.NaN} renders as an EMPTY cell (series absent).
     * Rows are appended with an absolute ts offset relative to {@link #T0}.
     */
    static final class PromFile {
        private final String[] names;
        private final List<String> rows = new ArrayList<>();

        PromFile(String... names) {
            this.names = names;
        }

        PromFile row(long offMs, double... v) {
            StringBuilder b = new StringBuilder().append(offMs / 1000);
            for (double x : v) b.append(',').append(Double.isNaN(x) ? "" : String.format(java.util.Locale.ROOT, "%.3f", x));
            b.append(',').append(T0 + offMs);
            rows.add(b.toString());
            return this;
        }

        /** 1 Hz-ish scrapes from {@code fromMs} to {@code toMs}; value i = f(offMs) for each column. */
        PromFile scrapes(long fromMs, long toMs, long stepMs, java.util.function.LongFunction<double[]> f) {
            for (long off = fromMs; off <= toMs; off += stepMs) row(off, f.apply(off));
            return this;
        }

        void write(Path dir, int rps, int rep) throws IOException {
            Files.createDirectories(dir);
            Files.writeString(dir.resolve(rps + "_" + rep + "_prom.csv"),
                    "t_secs," + String.join(",", names) + ",ts_ms\n" + String.join("\n", rows) + "\n");
        }
    }

    /** Number of timestamps (epoch ms) at or before {@code t}: a monotonically increasing counter driven by event times. */
    static double cum(List<Long> eventMs, long t) {
        return eventMs.stream().filter(x -> x <= t).count();
    }
}
