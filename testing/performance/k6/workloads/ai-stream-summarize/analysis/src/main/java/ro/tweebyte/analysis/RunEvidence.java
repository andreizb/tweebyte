package ro.tweebyte.analysis;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Window-correct evidence for one run (script.js schema 2). Every numeric field is nullable:
 * {@code null} means UNAVAILABLE and is exported as an empty cell, never 0. Each server-side figure has a
 * status string that says WHY it is unavailable.
 *
 * <p>Two kinds of completion evidence are kept apart on purpose:
 * <ul>
 *   <li><b>client</b>: validated complete SSE streams ({@code mainSuccessDone}, {@code clientSuccessInSpan});</li>
 *   <li><b>server</b>: {@code tweebyte_stream_terminal_total{outcome="completed"}} for this run's workload and
 *       arm (MVC only). "completed" means the server called {@code SseEmitter.complete()}; it is not proof that
 *       the client received the whole body, so a positive server-minus-client difference is expected under
 *       failure and is reported, not hidden.</li>
 * </ul>
 *
 * <p>All server deltas share one scrape-aligned {@link PromWindow.Span} inside the main window. The client
 * completions in {@code clientSuccessInSpan} are counted over that same span.
 *
 * <p>Pool-wide {@code tweebyte_pool_worker_busy_seconds_total} yields mean occupied workers (delta / elapsed
 * seconds) and utilization: a FRACTION (0..1) of the configured capacity {@code tweebyte_pool_max_size}, which is
 * also compared with the pool size the run requested ({@code poolSizeCheck}). It is never divided by completed streams: it is not a residency.
 * {@code tweebyte_pool_tasks_completed} is not used anywhere.
 */
public record RunEvidence(
        String level,                 // raw-outcomes | summary-only
        Integer schema,
        Integer mainSecs,
        Long mainStartMs, Long mainEndMs,
        Long attemptedMain, Long interruptedMain,
        Long mainDone, Long mainSuccessDone, Long drainDone, Long drainSuccessDone,
        Map<String, Long> outcomes,
        Stats.Summary success,
        // scrape-aligned server window (null when unavailable)
        Long spanStartMs, Long spanEndMs, Double spanElapsedS,
        Long clientSuccessInSpan, Long clientIncompleteInSpan,
        // MVC stream_terminal (workload + arm of this run). Completed is the headline server evidence.
        Double termCompleted, Double termFailed, Double termCancelled, Double termRejected, String termStatus,
        // worker residency, COMPLETED streams only: mean = delta(sum) / delta(count), matching labels
        Double residencyCount, Double residencySumS, Double residencyMeanS, String residencyStatus,
        // pool-wide worker time
        Double busyDeltaS, Double meanOccupiedWorkers, Double poolSizeScraped, Double poolSizeRequested,
        String poolSizeCheck, Double utilization, String busyStatus,
        // pre-existing ai_e2e terminal series (W1/W2, both stacks, buffered too); W0 does not emit it
        Double e2eSuccess, Double e2eError, Double e2eCancel,
        Double rejectDeltaMain,
        // Server vs client EXACT counts over the same span and their difference. The status only says whether the
        // two counts are equal; the tolerance is ADVISORY text and never decides pass, fail or stop.
        Double reconcileServer, Double reconcileClient, Double reconcileDiff, String reconcileStatus,
        String reconcileBasis, String reconcileAdvisory,
        String notes
) {
    public static final List<String> COLUMNS = List.of(
            "schema", "evidence_level", "main_secs", "main_start_ms", "main_end_ms",
            "attempted_main", "interrupted_main", "main_done", "main_success_done", "drain_done", "drain_success_done",
            "attempted_rps", "success_completion_rps",
            "out_success", "out_indeterminate", "out_incomplete", "out_cancelled",
            "success_count", "success_mean", "success_p50", "success_p95", "success_p99", "success_p999",
            "success_max", "success_gt30", "success_gt45",
            "span_start_ms", "span_end_ms", "span_elapsed_s", "client_success_in_span", "client_incomplete_in_span",
            "srv_term_completed", "srv_term_failed", "srv_term_cancelled", "srv_term_rejected", "srv_term_status",
            "residency_count", "residency_sum_s", "residency_mean_s", "residency_status",
            "busy_delta_s", "mean_occupied_workers", "pool_size_scraped", "pool_size_requested", "pool_size_check",
            "worker_utilization", "busy_status",
            "srv_e2e_success", "srv_e2e_error", "srv_e2e_cancel", "reject_delta_main",
            "reconcile_server", "reconcile_client", "reconcile_diff", "reconcile_status", "reconcile_basis",
            "reconcile_advisory", "evidence_notes");

    public Double attemptedRps() {
        return attemptedMain == null || mainSecs == null || mainSecs <= 0 ? null : attemptedMain / (double) mainSecs;
    }

    public Double successCompletionRps() {
        return mainSuccessDone == null || mainSecs == null || mainSecs <= 0 ? null : mainSuccessDone / (double) mainSecs;
    }

    long out(String k) {
        return outcomes == null ? 0 : outcomes.getOrDefault(k, 0L);
    }

    public List<String> toCells() {
        List<String> c = new ArrayList<>();
        c.add(i(schema)); c.add(s(level)); c.add(i(mainSecs)); c.add(l(mainStartMs)); c.add(l(mainEndMs));
        c.add(l(attemptedMain)); c.add(l(interruptedMain)); c.add(l(mainDone)); c.add(l(mainSuccessDone));
        c.add(l(drainDone)); c.add(l(drainSuccessDone));
        c.add(d(attemptedRps())); c.add(d(successCompletionRps()));
        c.add(outcomes == null ? "" : String.valueOf(out("success")));
        c.add(outcomes == null ? "" : String.valueOf(out("indeterminate")));
        c.add(outcomes == null ? "" : String.valueOf(out("incomplete")));
        c.add(outcomes == null ? "" : String.valueOf(out("cancelled")));
        if (success == null) {
            for (int k = 0; k < 9; k++) c.add("");
        } else {
            c.add(String.valueOf(success.count())); c.add(d(success.mean())); c.add(d(success.p50()));
            c.add(d(success.p95())); c.add(d(success.p99())); c.add(d(success.p999())); c.add(d(success.max()));
            c.add(String.valueOf(success.gt30s())); c.add(String.valueOf(success.gt45s()));
        }
        c.add(l(spanStartMs)); c.add(l(spanEndMs)); c.add(d(spanElapsedS)); c.add(l(clientSuccessInSpan)); c.add(l(clientIncompleteInSpan));
        c.add(d(termCompleted)); c.add(d(termFailed)); c.add(d(termCancelled)); c.add(d(termRejected)); c.add(s(termStatus));
        c.add(d(residencyCount)); c.add(d(residencySumS)); c.add(d6(residencyMeanS)); c.add(s(residencyStatus));
        c.add(d(busyDeltaS)); c.add(d(meanOccupiedWorkers)); c.add(d(poolSizeScraped)); c.add(d(poolSizeRequested));
        c.add(s(poolSizeCheck)); c.add(d6(utilization)); c.add(s(busyStatus));
        c.add(d(e2eSuccess)); c.add(d(e2eError)); c.add(d(e2eCancel)); c.add(d(rejectDeltaMain));
        c.add(d(reconcileServer)); c.add(d(reconcileClient)); c.add(d(reconcileDiff)); c.add(s(reconcileStatus));
        c.add(s(reconcileBasis)); c.add(s(reconcileAdvisory)); c.add(s(notes));
        return c;
    }

    private static String i(Integer v) { return v == null ? "" : String.valueOf(v); }
    private static String l(Long v) { return v == null ? "" : String.valueOf(v); }
    private static String s(String v) { return v == null ? "" : v.replace(",", ";"); }
    private static String d(Double v) { return v == null || v.isNaN() ? "" : String.format(java.util.Locale.ROOT, "%.3f", v); }
    private static String d6(Double v) { return v == null || v.isNaN() ? "" : String.format(java.util.Locale.ROOT, "%.6f", v); }

    /** Rebuild from runs.csv cells keyed by column name; returns null for legacy rows (no evidence_level). */
    public static RunEvidence fromCells(Map<String, String> m) {
        String level = m.getOrDefault("evidence_level", "");
        if (level.isEmpty()) return null;
        Map<String, Long> out = new LinkedHashMap<>();
        for (String k : List.of("success", "indeterminate", "incomplete", "cancelled")) {
            Long v = pl(m.get("out_" + k));
            if (v != null) out.put(k, v);
        }
        Stats.Summary su = pl(m.get("success_count")) == null ? null : new Stats.Summary(
                pl(m.get("success_count")), nan(m.get("success_mean")), nan(m.get("success_p50")), nan(m.get("success_p95")),
                nan(m.get("success_p99")), nan(m.get("success_p999")), nan(m.get("success_max")),
                orZero(pl(m.get("success_gt30"))), orZero(pl(m.get("success_gt45"))));
        return new RunEvidence(level, pi(m.get("schema")), pi(m.get("main_secs")), pl(m.get("main_start_ms")), pl(m.get("main_end_ms")),
                pl(m.get("attempted_main")), pl(m.get("interrupted_main")), pl(m.get("main_done")), pl(m.get("main_success_done")),
                pl(m.get("drain_done")), pl(m.get("drain_success_done")), out.isEmpty() ? null : out, su,
                pl(m.get("span_start_ms")), pl(m.get("span_end_ms")), pd(m.get("span_elapsed_s")),
                pl(m.get("client_success_in_span")), pl(m.get("client_incomplete_in_span")),
                pd(m.get("srv_term_completed")), pd(m.get("srv_term_failed")), pd(m.get("srv_term_cancelled")),
                pd(m.get("srv_term_rejected")), m.getOrDefault("srv_term_status", ""),
                pd(m.get("residency_count")), pd(m.get("residency_sum_s")), pd(m.get("residency_mean_s")),
                m.getOrDefault("residency_status", ""),
                pd(m.get("busy_delta_s")), pd(m.get("mean_occupied_workers")), pd(m.get("pool_size_scraped")),
                pd(m.get("pool_size_requested")), m.getOrDefault("pool_size_check", ""),
                pd(m.get("worker_utilization")), m.getOrDefault("busy_status", ""),
                pd(m.get("srv_e2e_success")), pd(m.get("srv_e2e_error")), pd(m.get("srv_e2e_cancel")), pd(m.get("reject_delta_main")),
                pd(m.get("reconcile_server")), pd(m.get("reconcile_client")), pd(m.get("reconcile_diff")),
                m.getOrDefault("reconcile_status", ""), m.getOrDefault("reconcile_basis", ""),
                m.getOrDefault("reconcile_advisory", ""), m.getOrDefault("evidence_notes", ""));
    }

    private static long orZero(Long v) { return v == null ? 0 : v; }
    private static double nan(String s) { Double v = pd(s); return v == null ? Double.NaN : v; }
    private static Integer pi(String s) { return s == null || s.isBlank() ? null : Integer.valueOf(s.trim()); }
    private static Long pl(String s) { return s == null || s.isBlank() ? null : Long.valueOf(s.trim()); }
    private static Double pd(String s) { return s == null || s.isBlank() ? null : Double.valueOf(s.trim()); }
}
