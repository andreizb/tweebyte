package ro.tweebyte.analysis;

import java.util.Arrays;

/**
 * Exact order statistics over raw durations. {@link #percentile} uses the same linear
 * interpolation k6 applies to its Trend sink (index = p * (n - 1)), so raw-derived and
 * k6-reported percentiles agree on identical samples.
 */
final class Stats {
    private Stats() {
    }

    /** @param sorted ascending values; @param p in [0, 1]. NaN for an empty sample. */
    static double percentile(double[] sorted, double p) {
        int n = sorted.length;
        if (n == 0) return Double.NaN;
        double idx = p * (n - 1);
        int lo = (int) Math.floor(idx);
        int hi = (int) Math.ceil(idx);
        return sorted[lo] + (idx - lo) * (sorted[hi] - sorted[lo]);
    }

    static double mean(double[] xs) {
        if (xs.length == 0) return Double.NaN;
        double s = 0;
        for (double x : xs) s += x;
        return s / xs.length;
    }

    static double max(double[] xs) {
        if (xs.length == 0) return Double.NaN;
        double m = xs[0];
        for (double x : xs) if (x > m) m = x;
        return m;
    }

    static long countAbove(double[] xs, double threshold) {
        long c = 0;
        for (double x : xs) if (x > threshold) c++;
        return c;
    }

    /** One validated-success population summarised the way the report retains it. */
    record Summary(long count, double mean, double p50, double p95, double p99, double p999, double max,
                   long gt30s, long gt45s) {
        static Summary of(double[] values) {
            double[] s = values.clone();
            Arrays.sort(s);
            return new Summary(s.length, Stats.mean(s), Stats.percentile(s, 0.50), Stats.percentile(s, 0.95),
                    Stats.percentile(s, 0.99), Stats.percentile(s, 0.999), Stats.max(s),
                    Stats.countAbove(s, 30_000), Stats.countAbove(s, 45_000));
        }
    }
}
