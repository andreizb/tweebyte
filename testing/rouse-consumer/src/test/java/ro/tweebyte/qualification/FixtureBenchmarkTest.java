package ro.tweebyte.qualification;

import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.SplittableRandom;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicReference;
import java.util.concurrent.atomic.LongAdder;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** Same deterministic post workload for reference and locally supplied consumer providers. */
class FixtureBenchmarkTest {
    private static final String ADAPTER = System.getProperty("rouse.adapter", "reference-jdbc");
    private static final long SEED = 0x5457454542595445L;
    private static final int USERS = 16;
    private static final int POSTS_PER_USER = 32;
    private static final int CREATE_COUNT = USERS * POSTS_PER_USER;
    private static final int UPDATE_COUNT = CREATE_COUNT / 8;
    private static final int DELETE_COUNT = CREATE_COUNT / 16;
    private static final int OPERATIONS_PER_REPETITION = CREATE_COUNT + USERS + UPDATE_COUNT + DELETE_COUNT + USERS;
    private static final int DEFAULT_WARMUPS = 1;
    private static final int DEFAULT_REPETITIONS = 5;
    private static FixtureAdapter adapter;

    @BeforeAll
    static void bootstrap() throws Exception {
        adapter = AdapterProviderLoader.load(ADAPTER);
        adapter.bootstrap().toCompletableFuture().join();
    }

    @AfterAll
    static void close() {
        if (adapter != null) adapter.close();
    }

    @Test
    void runsSameSeededCreateQueryUpdateDeleteWorkloadForSelectedProvider() {
        int warmups = positiveProperty("rouse.benchmark.warmups", DEFAULT_WARMUPS);
        int repetitions = positiveProperty("rouse.benchmark.repetitions", DEFAULT_REPETITIONS);
        List<String> bodies = seededBodies();
        for (int index = 0; index < warmups; index++) runOne(index, bodies, false);

        List<Repetition> measured = new ArrayList<>(repetitions);
        List<Long> allLatenciesNanos = new ArrayList<>();
        int errors = 0;
        for (int index = 0; index < repetitions; index++) {
            Repetition sample = runOne(index + warmups, bodies, true);
            measured.add(sample);
            allLatenciesNanos.addAll(sample.latenciesNanos());
            errors += sample.errors();
            System.out.printf("ROUSE_FIXTURE_BENCHMARK_REP {\"adapter\":\"%s\",\"rep\":%d,"
                            + "\"operations\":%d,\"elapsed_ms\":%.3f,\"throughput_ops_s\":%.2f,"
                            + "\"valid\":%s,\"errors\":%d,\"created\":%d,\"queried_rows\":%d,\"updated\":%d,"
                            + "\"deleted\":%d,\"remaining\":%d}%n",
                    ADAPTER, index + 1, OPERATIONS_PER_REPETITION, sample.elapsedNanos() / 1_000_000.0,
                    sample.throughputOpsPerSecond(), sample.errors() == 0, sample.errors(), sample.created(), sample.queriedRows(),
                    sample.updated(), sample.deleted(), sample.remaining());
            if (sample.firstFailure() != null) {
                System.out.printf("ROUSE_FIXTURE_BENCHMARK_FAILURE {\"adapter\":\"%s\",\"rep\":%d,\"cause_chain\":\"%s\"}%n",
                        ADAPTER, index + 1, sample.firstFailure());
            }
        }

        double meanThroughput = measured.stream().mapToDouble(Repetition::throughputOpsPerSecond).average().orElseThrow();
        double[] throughputInterval = bootstrapMeanInterval(measured.stream()
                .mapToDouble(Repetition::throughputOpsPerSecond).toArray(), SEED ^ 0x43495f39355f5631L);
        double p50 = percentileMillis(allLatenciesNanos, 0.50);
        double p95 = percentileMillis(allLatenciesNanos, 0.95);
        double p99 = percentileMillis(allLatenciesNanos, 0.99);

        System.out.printf("ROUSE_FIXTURE_BENCHMARK {\"contract\":\"post-v1\",\"adapter\":\"%s\","
                        + "\"seed\":\"%016x\",\"warmups\":%d,\"repetitions\":%d,"
                        + "\"jvm\":\"%s\",\"os_arch\":\"%s\",\"postgres_image_id\":\"%s\","
                        + "\"operations_per_rep\":%d,\"throughput_mean_ops_s\":%.2f,"
                        + "\"throughput_bootstrap_ci95_low\":%.2f,\"throughput_bootstrap_ci95_high\":%.2f,"
                        + "\"operation_latency_p50_ms\":%.3f,\"operation_latency_p95_ms\":%.3f,"
                        + "\"operation_latency_p99_ms\":%.3f,\"valid\":%s,\"errors\":%d}%n",
                ADAPTER, SEED, warmups, repetitions, System.getProperty("java.runtime.version"),
                System.getProperty("os.arch"), System.getenv().getOrDefault("ROUSE_PG_IMAGE_ID", "unrecorded"),
                OPERATIONS_PER_REPETITION, meanThroughput,
                throughputInterval[0], throughputInterval[1], p50, p95, p99, errors == 0, errors);

        assertEquals(0, errors, "workload operation errors");
        assertEquals(repetitions, measured.size());
        for (Repetition sample : measured) {
            assertEquals(CREATE_COUNT, sample.created());
            assertEquals(CREATE_COUNT, sample.queriedRows());
            assertEquals(UPDATE_COUNT, sample.updated());
            assertEquals(DELETE_COUNT, sample.deleted());
            assertEquals(CREATE_COUNT - DELETE_COUNT, sample.remaining());
            assertEquals(0, sample.errors());
        }
    }

    private static Repetition runOne(int repetition, List<String> bodies, boolean measure) {
        adapter.reset().toCompletableFuture().join();
        ConcurrentLinkedQueue<Long> latencies = new ConcurrentLinkedQueue<>();
        LongAdder errorCounter = new LongAdder();
        AtomicReference<String> firstFailure = new AtomicReference<>();
        List<FixtureAdapter.Post> created = new ArrayList<>(CREATE_COUNT);
        long runStarted = System.nanoTime();

        for (int batchStart = 0; batchStart < CREATE_COUNT; batchStart += 16) {
            List<CompletionStage<FixtureAdapter.Post>> batch = new ArrayList<>(16);
            for (int index = batchStart; index < batchStart + 16; index++) {
                String author = "seed-user-" + index / POSTS_PER_USER;
                batch.add(track(adapter.create(author, bodies.get(index), "rouse-fixture-v1-" + index),
                        measure, latencies, errorCounter, firstFailure));
            }
            settleAll(batch);
            for (CompletionStage<FixtureAdapter.Post> operation : batch) {
                FixtureAdapter.Post post = settle(operation);
                if (post != null) created.add(post);
            }
        }

        int queriedRows = 0;
        for (int userIndex = 0; userIndex < USERS; userIndex++) {
            List<FixtureAdapter.Post> rows = settle(track(
                    adapter.findByAuthor("seed-user-" + userIndex, POSTS_PER_USER), measure, latencies, errorCounter, firstFailure));
            if (rows != null) queriedRows += rows.size();
        }

        List<CompletionStage<FixtureAdapter.Post>> updates = new ArrayList<>(UPDATE_COUNT);
        for (int index = 0; index < Math.min(CREATE_COUNT, created.size()); index += 8) {
            updates.add(track(adapter.updateBody(created.get(index).id(), "updated-" + bodies.get(index)),
                    measure, latencies, errorCounter, firstFailure));
        }
        settleAll(updates);
        int updated = (int) updates.stream().filter(operation -> settle(operation) != null).count();

        int deleted = 0;
        for (int index = 0; index < Math.min(CREATE_COUNT, created.size()); index += 16) {
            CompletionStage<Boolean> deletion = track(adapter.delete(created.get(index).id()), measure,
                    latencies, errorCounter, firstFailure);
            if (Boolean.TRUE.equals(settle(deletion))) deleted++;
        }

        int remaining = 0;
        for (int userIndex = 0; userIndex < USERS; userIndex++) {
            List<FixtureAdapter.Post> rows = settle(track(
                    adapter.findByAuthor("seed-user-" + userIndex, POSTS_PER_USER), measure, latencies, errorCounter, firstFailure));
            if (rows != null) remaining += rows.size();
        }

        long elapsedNanos = System.nanoTime() - runStarted;
        List<Long> sampleLatencies = measure ? List.copyOf(latencies) : List.of();
        double throughput = OPERATIONS_PER_REPETITION / (elapsedNanos / 1_000_000_000.0);
        return new Repetition(repetition, elapsedNanos, throughput, created.size(), queriedRows, updated, deleted,
                remaining, errorCounter.intValue(), firstFailure.get(), sampleLatencies);
    }

    private static <T> CompletionStage<T> track(CompletionStage<T> operation, boolean measure,
                                                 ConcurrentLinkedQueue<Long> latencies, LongAdder errors,
                                                 AtomicReference<String> firstFailure) {
        long started = System.nanoTime();
        return operation.whenComplete((ignored, failure) -> {
            if (failure != null) {
                errors.increment();
                firstFailure.compareAndSet(null, safeCauseChain(failure));
            }
            if (measure) latencies.add(System.nanoTime() - started);
        });
    }

    /** Log exception types and SQLState only; never emit messages, which may contain row or connection data. */
    private static String safeCauseChain(Throwable failure) {
        List<String> types = new ArrayList<>();
        Throwable current = failure;
        for (int depth = 0; current != null && depth < 8; depth++, current = current.getCause()) {
            String name = current.getClass().getSimpleName().replaceAll("[^A-Za-z0-9_$]", "");
            String item = name.isBlank() ? "Throwable" : name;
            if (current instanceof java.sql.SQLException sql && sql.getSQLState() != null) {
                item += "[sqlstate=" + sql.getSQLState().replaceAll("[^A-Za-z0-9]", "") + "]";
            }
            types.add(item);
        }
        return String.join("->", types);
    }

    private static void settleAll(List<? extends CompletionStage<?>> operations) {
        CompletableFuture.allOf(operations.stream().map(CompletionStage::toCompletableFuture)
                .toArray(CompletableFuture[]::new)).handle((ignored, failure) -> null).join();
    }

    private static <T> T settle(CompletionStage<T> operation) {
        try {
            return operation.toCompletableFuture().join();
        } catch (CompletionException failure) {
            return null;
        }
    }

    private static List<String> seededBodies() {
        SplittableRandom random = new SplittableRandom(SEED);
        List<String> bodies = new ArrayList<>(CREATE_COUNT);
        for (int index = 0; index < CREATE_COUNT; index++) {
            byte[] payload = new byte[96];
            for (int byteIndex = 0; byteIndex < payload.length; byteIndex++) {
                payload[byteIndex] = (byte) random.nextInt(32, 127);
            }
            bodies.add(new String(payload, StandardCharsets.US_ASCII));
        }
        return List.copyOf(bodies);
    }

    private static int positiveProperty(String name, int defaultValue) {
        int value = Integer.parseInt(System.getProperty(name, Integer.toString(defaultValue)));
        if (value < 1) throw new IllegalArgumentException(name + " must be at least 1");
        return value;
    }

    private static double percentileMillis(List<Long> values, double percentile) {
        if (values.isEmpty()) return 0;
        List<Long> sorted = values.stream().sorted().toList();
        int index = Math.max(0, (int) Math.ceil(percentile * sorted.size()) - 1);
        return sorted.get(index) / 1_000_000.0;
    }

    private static double[] bootstrapMeanInterval(double[] samples, long seed) {
        SplittableRandom random = new SplittableRandom(seed);
        double[] bootstrapMeans = new double[10_000];
        for (int rep = 0; rep < bootstrapMeans.length; rep++) {
            double sum = 0;
            for (int index = 0; index < samples.length; index++) sum += samples[random.nextInt(samples.length)];
            bootstrapMeans[rep] = sum / samples.length;
        }
        java.util.Arrays.sort(bootstrapMeans);
        return new double[]{bootstrapMeans[249], bootstrapMeans[9_749]};
    }

    private record Repetition(int index, long elapsedNanos, double throughputOpsPerSecond, int created,
                              int queriedRows, int updated, int deleted, int remaining, int errors,
                              String firstFailure, List<Long> latenciesNanos) {
    }
}
