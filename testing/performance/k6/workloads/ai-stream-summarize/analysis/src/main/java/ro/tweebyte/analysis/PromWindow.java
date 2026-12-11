package ro.tweebyte.analysis;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * Window-correct deltas from a per-run {@code <c>_<i>_prom.csv}. The poller records an absolute
 * {@code ts_ms} per scrape and an EMPTY cell for any series the scrape did not contain.
 *
 * <p>A window is a {@link Span} of SCRAPES: the first good scrape at or after the window start and the
 * last good scrape at or before its end. The span is therefore never wider than the window, so a stream
 * that terminates after the main window closed (drain) is never counted into the main delta; the cost is
 * that the span can be up to one poll interval narrower per side. All server deltas of a run share one
 * span, and the client's completions are counted over the SAME span for reconciliation. Counter
 * values are never interpolated.
 *
 * <p>Every delta carries an explicit status instead of a silent number:
 * <ul>
 *   <li>{@code ok}: both endpoints present and the counter never decreased between consecutive scrapes;</li>
 *   <li>{@code missing}: the column is absent, or blank at an endpoint (the backend does not emit it);</li>
 *   <li>{@code counter-reset}: a decrease anywhere inside the span (JVM restart or registry reset), even when the
 *       counter has since climbed back above its old value. The delta is not guessed.</li>
 * </ul>
 * A "good" scrape has at least one non-empty metric cell, so a failed scrape (all blank) neither ends a span
 * nor masquerades as a missing metric.
 */
final class PromWindow {
    private final long[] ts;
    private final boolean[] good;
    private final Map<String, double[]> cols = new HashMap<>();

    private PromWindow(long[] ts, boolean[] good) {
        this.ts = ts;
        this.good = good;
    }

    /** A scrape-aligned window: row indices and the timestamps of those scrapes. */
    record Span(int i0, int i1, long startMs, long endMs) {
        double elapsedS() {
            return (endMs - startMs) / 1000.0;
        }
    }

    /** A counter delta with its status. {@code value} is null unless status is {@code ok}. */
    record Delta(Double value, String status) {
        static Delta ok(double v) { return new Delta(v, "ok"); }
        static Delta missing() { return new Delta(null, "missing"); }
        static Delta reset() { return new Delta(null, "counter-reset"); }
        boolean isOk() { return "ok".equals(status); }
    }

    /** @return null when the file is absent, unreadable or has no ts_ms column (legacy poller). */
    static PromWindow read(Path prom) {
        if (prom == null || !Files.exists(prom)) return null;
        try {
            List<String> lines = Files.readAllLines(prom);
            if (lines.size() < 2) return null;
            String[] h = lines.get(0).split(",", -1);
            int tsIdx = Arrays.asList(h).indexOf("ts_ms");
            if (tsIdx < 0) return null;
            int n = lines.size() - 1;
            long[] ts = new long[n];
            boolean[] good = new boolean[n];
            Map<String, double[]> data = new HashMap<>();
            for (int c = 0; c < h.length; c++) {
                if (c == tsIdx || h[c].equals("t_secs")) continue;
                double[] a = new double[n];
                Arrays.fill(a, Double.NaN);
                data.put(h[c], a);
            }
            for (int i = 0; i < n; i++) {
                String[] f = lines.get(i + 1).split(",", -1);
                ts[i] = tsIdx < f.length && !f[tsIdx].isEmpty() ? Long.parseLong(f[tsIdx].trim()) : Long.MIN_VALUE;
                for (int c = 0; c < h.length && c < f.length; c++) {
                    if (c == tsIdx || f[c].isEmpty() || !data.containsKey(h[c])) continue;
                    try {
                        data.get(h[c])[i] = Double.parseDouble(f[c]);
                        good[i] = true;
                    } catch (NumberFormatException ignored) {
                        // leave NaN: unavailable
                    }
                }
            }
            PromWindow w = new PromWindow(ts, good);
            w.cols.putAll(data);
            return w;
        } catch (IOException | NumberFormatException e) {
            return null;
        }
    }

    boolean hasColumn(String column) {
        return cols.containsKey(column);
    }

    /** First good scrape at/after t0 .. last good scrape at/before t1; null when fewer than two scrapes fit. */
    Span span(long t0, long t1) {
        if (t0 < 0 || t1 <= t0) return null;
        int i0 = -1, i1 = -1;
        for (int i = 0; i < ts.length; i++) {
            if (!good[i] || ts[i] == Long.MIN_VALUE) continue;
            if (i0 < 0 && ts[i] >= t0) i0 = i;
            if (ts[i] <= t1) i1 = i;
        }
        if (i0 < 0 || i1 <= i0) return null;
        return new Span(i0, i1, ts[i0], ts[i1]);
    }

    /** Whole-file span (first to last good scrape); used for the cell-wide figures, labelled as such. */
    Span wholeSpan() {
        int i0 = -1, i1 = -1;
        for (int i = 0; i < ts.length; i++) {
            if (!good[i] || ts[i] == Long.MIN_VALUE) continue;
            if (i0 < 0) i0 = i;
            i1 = i;
        }
        return i0 < 0 || i1 <= i0 ? null : new Span(i0, i1, ts[i0], ts[i1]);
    }

    /** Counter delta over a span with explicit missing / reset handling. */
    Delta delta(String column, Span s) {
        double[] v = cols.get(column);
        if (v == null || s == null) return Delta.missing();
        if (Double.isNaN(v[s.i0()]) || Double.isNaN(v[s.i1()])) return Delta.missing();
        double prev = Double.NaN;
        for (int i = s.i0(); i <= s.i1(); i++) {
            if (!good[i] || Double.isNaN(v[i])) continue;   // a failed scrape in the middle is skipped
            if (!Double.isNaN(prev) && v[i] < prev) return Delta.reset();
            prev = v[i];
        }
        return Delta.ok(v[s.i1()] - v[s.i0()]);
    }

    /** Gauge value at the END of the span (e.g. configured pool size); null when blank. */
    Double gaugeAtEnd(String column, Span s) {
        double[] v = cols.get(column);
        if (v == null || s == null || Double.isNaN(v[s.i1()])) return null;
        return v[s.i1()];
    }

    /** Median spacing between good scrapes, seconds (0 when unknown). */
    double pollSecs() {
        List<Long> d = new ArrayList<>();
        long last = Long.MIN_VALUE;
        for (int i = 0; i < ts.length; i++) {
            if (!good[i] || ts[i] == Long.MIN_VALUE) continue;
            if (last != Long.MIN_VALUE) d.add(ts[i] - last);
            last = ts[i];
        }
        if (d.isEmpty()) return 0;
        d.sort(null);
        return d.get(d.size() / 2) / 1000.0;
    }
}
