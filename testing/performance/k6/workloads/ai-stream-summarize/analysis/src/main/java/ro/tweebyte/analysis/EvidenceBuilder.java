package ro.tweebyte.analysis;

import com.fasterxml.jackson.databind.JsonNode;

import java.io.IOException;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Builds {@link RunEvidence} for one schema-2 run from the k6 summary JSON, the raw per-request log and the
 * windowed Prometheus scrape. Nothing is invented: a value that cannot be established stays {@code null}
 * (unavailable) and its status string names the reason.
 *
 * <p>Server evidence uses the final MVC backend contract (confirmed against the backend revision under review):
 * <ul>
 *   <li>{@code tweebyte_stream_terminal_total{workload,arm,outcome}}: counted once per stream after its final
 *       active slice. The run's OWN workload and arm select the series; other workloads, the other arm and other
 *       outcomes are never mixed in.</li>
 *   <li>{@code tweebyte_stream_worker_residency_seconds_count/_sum}: mean residency of COMPLETED streams is
 *       delta(sum) / delta(count) over the same span with the same labels. The summary's quantile series are never
 *       read or averaged.</li>
 *   <li>{@code tweebyte_pool_worker_busy_seconds_total}: pool-wide worker time. delta / elapsed = mean occupied
 *       workers; / pool size = utilization. Never divided by streams, never used as a residency.</li>
 * </ul>
 * {@code tweebyte_pool_tasks_completed} is deliberately not read.
 */
final class EvidenceBuilder {
    /**
     * ADVISORY tolerance for server-vs-client counts: floor, relative part and a 50 ms clock-skew allowance per edge.
     * It only produces the {@code reconcile_advisory} text. It never decides whether a run passes or stops, and never
     * changes {@code reconcile_status}, which compares the two exact counts.
     */
    static final double ADVISORY_ABS = 5.0;
    static final double ADVISORY_REL = 0.005;
    static final double SKEW_S = 0.05;
    /** Median scrape spacing above which server evidence is refused (the poller runs at 1 s). */
    static final double MAX_POLL_SECS = 5.0;

    private EvidenceBuilder() {
    }

    static RunEvidence build(Path runTxt, JsonNode summary, String workload, int targetRps) {
        if (!summary.path("schema").isNumber()) return null;   // legacy run
        List<String> notes = new ArrayList<>();
        String stack = summary.path("stack").asText("");
        String arm = summary.path("dispatch_mode").asText("");
        String transport = summary.path("transport").asText("sse");
        RawOutcomes raw = null;
        Path rawFile = RawOutcomes.siblingOf(runTxt);
        if (rawFile != null) {
            try {
                raw = RawOutcomes.read(rawFile);
            } catch (IOException e) {
                notes.add("raw-outcomes-unreadable");
            }
        } else {
            notes.add("raw-outcomes-missing");
        }
        int mainSecs = summary.path("phase_secs").path("main").asInt(0);
        Long attempted = lng(summary, "attempted_main");
        Long interrupted = lng(summary, "interrupted_main");
        Map<String, Long> outcomes = new LinkedHashMap<>();
        for (var it = summary.path("outcomes").fields(); it.hasNext(); ) {
            var e = it.next();
            outcomes.put(e.getKey(), e.getValue().asLong());
        }
        Stats.Summary success;
        Long mainDone = lng(summary, "main_done"), mainSuccessDone = lng(summary, "main_success_done");
        Long drainDone = lng(summary, "drain_done"), drainSuccessDone = lng(summary, "drain_success_done");
        long mainStart = -1, mainEnd = -1;
        String level;
        if (raw != null && raw.mainStartMs >= 0) {
            level = "raw-outcomes";
            mainStart = raw.mainStartMs;
            mainEnd = raw.mainEndMs();
            if (raw.mainDurMs > 0) mainSecs = (int) Math.round(raw.mainDurMs / 1000.0);
            outcomes = new LinkedHashMap<>(raw.startedMain);
            mainDone = raw.mainDone;
            mainSuccessDone = raw.mainSuccessDone;
            drainDone = raw.drainDone;
            drainSuccessDone = raw.drainSuccessDone;
            success = Stats.Summary.of(raw.successDurations());
            long recordedSummary = summary.path("requests").asLong(-1);
            if (recordedSummary >= 0 && recordedSummary != raw.mainRecords) {
                notes.add("raw_summary_mismatch(raw=" + raw.mainRecords + ";summary=" + recordedSummary + ")");
            }
            if (raw.badLines > 0) notes.add("raw_bad_lines=" + raw.badLines);
            if (attempted != null) interrupted = Math.max(0, attempted - raw.mainRecords);
        } else {
            level = "summary-only";
            JsonNode s = summary.path("success");
            success = s.path("count").isNumber() ? new Stats.Summary(s.path("count").asLong(), num(s, "mean"), num(s, "p50"),
                    num(s, "p95"), num(s, "p99"), num(s, "p999"), num(s, "max"),
                    s.path("gt_30s").asLong(0), s.path("gt_45s").asLong(0)) : null;
            if (raw != null) notes.add("raw-window-header-missing");
            notes.add("main-window-unavailable");
        }
        if (interrupted != null && interrupted > 0) notes.add("interrupted=" + interrupted + "(latency right-censored)");

        Server sv = server(runTxt, summary, workload, stack, arm, transport, targetRps, attempted, mainSecs,
                mainStart, mainEnd, mainSuccessDone, raw, notes);
        return new RunEvidence(level, summary.path("schema").asInt(), mainSecs > 0 ? mainSecs : null,
                mainStart >= 0 ? mainStart : null, mainEnd >= 0 ? mainEnd : null,
                attempted, interrupted, mainDone, mainSuccessDone, drainDone, drainSuccessDone, outcomes, success,
                sv.spanStart, sv.spanEnd, sv.elapsed, sv.clientSuccess, sv.clientIncomplete,
                sv.tCompleted, sv.tFailed, sv.tCancelled, sv.tRejected, sv.termStatus,
                sv.rCount, sv.rSum, sv.rMean, sv.resStatus,
                sv.busy, sv.workers, sv.poolSize, sv.poolRequested, sv.poolCheck, sv.util, sv.busyStatus,
                sv.e2eSuccess, sv.e2eError, sv.e2eCancel, sv.reject,
                sv.recServer, sv.recClient, sv.recDiff, sv.recStatus, sv.recBasis, sv.recAdvisory, String.join(";", notes));
    }

    /** Mutable holder for the server-side half of the evidence. */
    private static final class Server {
        Long spanStart, spanEnd, clientSuccess, clientIncomplete;
        Double elapsed, tCompleted, tFailed, tCancelled, tRejected, rCount, rSum, rMean, busy, workers, poolSize, util;
        Double e2eSuccess, e2eError, e2eCancel, reject, recDiff, recServer, recClient, poolRequested;
        String termStatus, resStatus, busyStatus, recStatus, recBasis, recAdvisory, poolCheck;
    }

    private static Server server(Path runTxt, JsonNode summary, String workload, String stack, String arm, String transport,
                                 int targetRps, Long attempted, int mainSecs, long mainStart, long mainEnd,
                                 Long mainSuccessDone, RawOutcomes raw, List<String> notes) {
        Server sv = new Server();
        boolean reactive = "reactive".equals(stack);
        boolean buffered = "buffered".equals(transport);
        String wl = workload == null ? "" : workload.toLowerCase(java.util.Locale.ROOT);

        // 1) applicability: what the backend CAN emit for this stack / endpoint
        String termNa = reactive ? "unavailable-reactive"
                : buffered ? "unavailable-buffered"       // /buffered has no stream tracker
                : arm.isEmpty() ? "unavailable-no-dispatch-mode" : null;
        String busyNa = reactive ? "unavailable-reactive" : null;

        // 2) scrape availability
        Path prom = promSibling(runTxt);
        PromWindow pw = PromWindow.read(prom);
        String scrapeNa = null;
        PromWindow.Span span = null;
        if (pw == null) {
            scrapeNa = prom == null ? "unavailable-no-prom" : "unavailable-legacy-prom-no-ts";
        } else if (mainStart < 0) {
            scrapeNa = "unavailable-no-window";
        } else {
            span = pw.span(mainStart, mainEnd);
            if (span == null) scrapeNa = "unavailable-no-window";
            else if (pw.pollSecs() > MAX_POLL_SECS) scrapeNa = "unavailable-sparse-prom(poll=" + Math.round(pw.pollSecs()) + "s)";
        }
        if (span != null && scrapeNa == null) {
            sv.spanStart = span.startMs();
            sv.spanEnd = span.endMs();
            sv.elapsed = span.elapsedS();
            if (raw != null) {
                sv.clientSuccess = raw.successEndedIn(span.startMs(), span.endMs());
                sv.clientIncomplete = raw.incompleteEndedIn(span.startMs(), span.endMs());
            }
        }

        // 3) terminal counters + residency (MVC SSE only), labels = this run's workload and arm
        sv.termStatus = first(termNa, scrapeNa);
        sv.resStatus = sv.termStatus;
        if (sv.termStatus == null) {
            PromWindow.Delta dc = pw.delta(col(wl, arm, "completed"), span);
            sv.tCompleted = dc.value();
            sv.termStatus = dc.isOk() ? "ok" : "unavailable-" + dc.status();
            if (!dc.isOk()) notes.add("term-completed-" + dc.status());
            sv.tFailed = valueOrNote(pw, span, col(wl, arm, "failed"), "term-failed", notes);
            sv.tCancelled = valueOrNote(pw, span, col(wl, arm, "cancelled"), "term-cancelled", notes);
            sv.tRejected = valueOrNote(pw, span, col(wl, arm, "rejected"), "term-rejected", notes);
            PromWindow.Delta cnt = pw.delta("res_" + wl + "_" + arm + "_completed_count", span);
            PromWindow.Delta sum = pw.delta("res_" + wl + "_" + arm + "_completed_sum_s", span);
            if (!cnt.isOk() || !sum.isOk()) {
                sv.resStatus = "unavailable-" + ("counter-reset".equals(cnt.status()) || "counter-reset".equals(sum.status())
                        ? "counter-reset" : "missing");
            } else {
                sv.rCount = cnt.value();
                sv.rSum = sum.value();
                if (cnt.value() <= 0) {
                    sv.resStatus = "unavailable-zero-completed";   // delta(sum)/0 is undefined: not 0, not NaN
                } else {
                    sv.rMean = sum.value() / cnt.value();
                    sv.resStatus = "ok";
                }
            }
            if (sv.tCompleted != null && sv.rCount != null && Math.abs(sv.tCompleted - sv.rCount) > 0.5) {
                notes.add("residency-count!=terminal-completed(res=" + sv.rCount + ";term=" + sv.tCompleted + ")");
            }
        }

        // 4) pool-wide busy time
        sv.busyStatus = first(busyNa, scrapeNa);
        if (sv.busyStatus == null) {
            PromWindow.Delta b = pw.delta("worker_busy_s", span);
            if (!b.isOk()) {
                sv.busyStatus = "unavailable-" + ("counter-reset".equals(b.status()) ? "counter-reset" : "missing");
            } else if (span.elapsedS() <= 0) {
                sv.busyStatus = "unavailable-no-window";
            } else {
                sv.busy = b.value();
                sv.workers = b.value() / span.elapsedS();
                sv.busyStatus = "ok";
                // utilization = mean occupied workers / configured capacity (tweebyte_pool_max_size), a FRACTION
                Double ps = pw.gaugeAtEnd("pool_max_size", span);
                String tag = summary.path("pool_size").asText("");
                if (!tag.isEmpty() && tag.chars().allMatch(Character::isDigit)) sv.poolRequested = Double.parseDouble(tag);
                if (ps != null && ps > 0) {
                    sv.poolSize = ps;
                    sv.util = sv.workers / ps;
                    sv.poolCheck = sv.poolRequested == null ? "unavailable-no-requested-size"
                            : sv.poolRequested.doubleValue() == ps ? "ok"
                            : "MISMATCH(scraped=" + (long) (double) ps + ";requested=" + (long) (double) sv.poolRequested + ")";
                    if (sv.poolCheck.startsWith("MISMATCH")) notes.add("pool-size-" + sv.poolCheck);
                } else {
                    sv.poolCheck = "unavailable-no-scraped-size";
                    notes.add("pool-size-unavailable(utilization-unavailable)");
                }
            }
        }

        // 5) pre-existing ai_e2e terminal series and the main-window reject delta (diagnostic)
        if (scrapeNa == null) {
            sv.e2eSuccess = valueOrNote(pw, span, "ai_e2e_success_count", "e2e-success", null);
            sv.e2eError = valueOrNote(pw, span, "ai_e2e_error_count", "e2e-error", null);
            sv.e2eCancel = valueOrNote(pw, span, "ai_e2e_cancel_count", "e2e-cancel", null);
            if (!reactive) sv.reject = valueOrNote(pw, span, "rejections_total", "reject", null);
        }

        // 6) reconcile server evidence against the client's validated completions OVER THE SAME SPAN
        Double server = null;
        if ("ok".equals(sv.termStatus)) {
            server = sv.tCompleted;
            sv.recBasis = "stream_terminal.completed";
        } else if (scrapeNa == null && !"W0".equalsIgnoreCase(workload) && sv.e2eSuccess != null) {
            server = sv.e2eSuccess;
            sv.recBasis = "ai_e2e.success";
        }
        if (server == null) {
            sv.recStatus = reactive && "W0".equalsIgnoreCase(workload) ? "unavailable-reactive-w0"
                    : first(scrapeNa, sv.termStatus, "unavailable-no-server-evidence");
            sv.recBasis = sv.recBasis == null ? "" : sv.recBasis;
        } else if (sv.clientSuccess == null) {
            sv.recStatus = "unavailable-no-raw";
        } else {
            // EXACT counts and their difference. "equal" / "differs" only compares the two numbers.
            sv.recServer = server;
            sv.recClient = sv.clientSuccess.doubleValue();
            sv.recDiff = server - sv.clientSuccess;
            sv.recStatus = sv.recDiff == 0.0 ? "equal" : "differs";
            double flowing = attempted != null && mainSecs > 0 ? attempted / (double) mainSecs : targetRps;
            double tol = Math.max(ADVISORY_ABS, Math.max(ADVISORY_REL * sv.clientSuccess, 2.0 * flowing * SKEW_S));
            sv.recAdvisory = (Math.abs(sv.recDiff) <= tol ? "within" : "outside") + "-advisory-tolerance(" + Math.round(tol) + ")";
        }
        return sv;
    }

    /** Delta value when ok; otherwise null, with the reason appended to the notes (when given). */
    private static Double valueOrNote(PromWindow pw, PromWindow.Span span, String column, String label, List<String> notes) {
        PromWindow.Delta d = pw.delta(column, span);
        if (d.isOk()) return d.value();
        if (notes != null) notes.add(label + "-" + d.status());
        return null;
    }

    private static String col(String wl, String arm, String outcome) {
        return "term_" + wl + "_" + arm + "_" + outcome;
    }

    private static String first(String... xs) {
        for (String x : xs) if (x != null) return x;
        return null;
    }

    static Path promSibling(Path runTxt) {
        String s = runTxt.toString();
        return s.endsWith(".txt") ? Path.of(s.substring(0, s.length() - 4) + "_prom.csv") : null;
    }

    private static Long lng(JsonNode n, String k) {
        return n.path(k).isNumber() ? n.path(k).asLong() : null;
    }

    private static double num(JsonNode n, String k) {
        return n.path(k).isNumber() ? n.path(k).asDouble() : Double.NaN;
    }
}
