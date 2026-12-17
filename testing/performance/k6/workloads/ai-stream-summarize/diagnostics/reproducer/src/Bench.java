import jdk.jfr.*;

import reactor.core.publisher.*;
import reactor.core.scheduler.Schedulers;

import java.io.*;
import java.lang.management.ManagementFactory;
import java.nio.file.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
import java.util.concurrent.locks.LockSupport;
import java.util.stream.Stream;

/** Closed concurrency, one blocking iterator per slot. Each process runs one arm. */
public final class Bench {
    static boolean checkOnly;

    static int delayMillis(int i) {
        return i == 0 ? 142 : i % 7 == 0 ? 11 : 12;
    }

    public interface Client {
        Flux<String> stream(Trace trace);
    }

    public static final int N = 150, WARM = 2, MEASURED = 4;
    public static final long NS = 1000000L;
    static final AtomicInteger left = new AtomicInteger();
    static final AtomicReference<Throwable> failed = new AtomicReference<>();
    static final CountDownLatch release = new CountDownLatch(1);
    static volatile long go;

    static final class Trace {
        final int slot, round;
        final String prompt;
        int n, received, scheduled, started, seen, inline;
        long begin,
                finish,
                requested,
                late,
                maxLate,
                firstArm,
                lastFire,
                rearm,
                tail,
                timerThread,
                late10,
                late50,
                delayHash;
        long firstThread, deliveryThread;
        int minTimer = 100000, maxTimer;

        Trace(int slot, int round) {
            this.slot = slot;
            this.round = round;
            this.prompt = "req-" + slot + "-" + round;
        }

        String token(int i) {
            return prompt + "-item-" + i;
        }

        Mono<Long> delay(int i) {
            int ms = delayMillis(i);
            return Mono.defer(
                    () -> {
                        if (scheduled++ != i) throw new AssertionError("arm order");
                        delayHash = 31 * delayHash + ms;
                        requested += ms * NS;
                        Mono<Long> clock = Mono.delay(Duration.ofMillis(ms));
                        long arm = System.nanoTime();
                        if (i == 0) firstArm = arm;
                        else rearm += arm - lastFire;
                        return clock.doOnNext(
                                v -> {
                                    long fire = System.nanoTime();
                                    long excess = fire - arm - ms * NS;
                                    lastFire = fire;
                                    late += excess;
                                    if (n++ != i || excess < 0)
                                        throw new AssertionError("callback");
                                    timerThread = Thread.currentThread().threadId();
                                    if (i == 0) firstThread = timerThread;
                                    minTimer = Math.min(minTimer, (int) timerThread);
                                    maxTimer = Math.max(maxTimer, (int) timerThread);
                                    maxLate = Math.max(maxLate, excess);
                                    if (excess >= 10 * NS) late10++;
                                    if (excess >= 50 * NS) late50++;
                                });
                    });
        }

        Flux<String> generate(String request) {
            if (!request.equals(prompt) || started++ != 0)
                throw new AssertionError("request mismatch");
            if (checkOnly) {
                // Validate request and delivery independently of Mono.delay and the load loop.
                return Flux.range(0, N)
                        .hide()
                        .map(
                                i -> {
                                    if (i == 0) firstThread = Thread.currentThread().threadId();
                                    delayHash = 31 * delayHash + delayMillis(i);
                                    requested += NS * delayMillis(i);
                                    return token(i);
                                });
            }
            return delay(0).thenMany(Flux.range(0, N))
                    .concatMap(
                            i -> {
                                String value = token(i);
                                return i == 0 ? Mono.just(value) : delay(i).thenReturn(value);
                            });
        }

        void run(Client c) {
            if (!checkOnly) begin = System.nanoTime();
            try (Stream<String> stream =
                    c.stream(this)
                            .doOnNext(
                                    s -> {
                                        if (seen++ == 0) {
                                            deliveryThread = Thread.currentThread().threadId();
                                            inline = deliveryThread == firstThread ? 1 : 0;
                                        }
                                    })
                            .toStream()) {
                stream.forEach(
                        s -> {
                            if (received >= N || !token(received).equals(s))
                                throw new AssertionError("token mismatch " + received);
                            received++;
                        });
            }
            if (checkOnly) {
                if (received != N
                        || seen != N
                        || started != 1
                        || requested != 1909 * NS
                        || scheduled != 0) throw new AssertionError("untimed check");
                return;
            }
            finish = System.nanoTime();
            tail = finish - lastFire;
            if (received != N
                    || n != N
                    || scheduled != N
                    || started != 1
                    || seen != N
                    || requested != 1909 * NS) throw new AssertionError("contract");
            if (finish - begin != firstArm - begin + requested + late + rearm + tail)
                throw new AssertionError("timeline");
        }

        String row() {
            return java.util.stream.LongStream.of(
                            slot,
                            round,
                            begin,
                            finish,
                            finish - begin,
                            requested,
                            late,
                            maxLate,
                            firstArm - begin,
                            rearm,
                            tail,
                            late10,
                            late50,
                            scheduled,
                            n,
                            received,
                            delayHash,
                            inline,
                            firstThread,
                            deliveryThread,
                            minTimer,
                            maxTimer)
                    .mapToObj(Long::toString)
                    .collect(java.util.stream.Collectors.joining(","));
        }
    }

    record Data(String body) {}

    private static void runSlot(
            int slot,
            int clients,
            List<Trace> list,
            Client client,
            Trace first,
            CountDownLatch ready) {
        try {
            ready.countDown();
            release.await();
            long target = go + slot * 1909L * NS / clients;
            for (long d; (d = target - System.nanoTime()) > 0; ) LockSupport.parkNanos(d);
            // Faster slots keep supplying filler until every
            // slot has four full streams.
            for (int r = 0; left.get() > 0 && failed.get() == null; r++) {
                Trace trace = new Trace(slot, r);
                trace.run(client);
                if (trace.delayHash != first.delayHash || trace.inline != first.inline)
                    throw new AssertionError("delay or handoff differs");
                list.add(trace);
                if (r + 1 == WARM + MEASURED) left.decrementAndGet();
            }
        } catch (Throwable e) {
            failed.compareAndSet(null, e);
        }
    }

    public static void main(String[] args) throws Exception {
        String arm = args[0];
        checkOnly = args[1].equals("check");
        if (!checkOnly && !args[1].equals("measure"))
            throw new IllegalArgumentException("expected check or measure");
        int clients = 800;
        Client client;
        if (arm.equals("reactor")) {
            try {
                Class.forName("org.springframework.ai.chat.client.ChatClient");
                throw new AssertionError("Spring present");
            } catch (ClassNotFoundException expected) {
                // The Reactor-only classpath must exclude Spring AI.
            }
            client =
                    t ->
                            t.generate(t.prompt)
                                    .map(Data::new)
                                    .publishOn(
                                            Boolean.getBoolean("inline")
                                                    ? Schedulers.immediate()
                                                    : Schedulers.boundedElastic())
                                    .map(Data::body)
                                    .filter(Objects::nonNull);
        } else if (arm.equals("spring")) {
            client = (Client) Class.forName("SpringPath").getConstructor().newInstance();
        } else throw new IllegalArgumentException(arm);
        System.out.println(
                "Java="
                        + System.getProperty("java.runtime.version")
                        + " Reactor="
                        + Flux.class.getPackage().getImplementationVersion()
                        + " timerPool="
                        + Schedulers.DEFAULT_POOL_SIZE
                        + " boundedElasticCap="
                        + Schedulers.DEFAULT_BOUNDED_ELASTIC_SIZE);
        if (Schedulers.DEFAULT_POOL_SIZE != 16 || Schedulers.DEFAULT_BOUNDED_ELASTIC_SIZE != 160)
            throw new AssertionError();
        Trace first = new Trace(0, -1);
        first.run(client);
        if (first.inline != (Boolean.getBoolean("inline") ? 1 : 0))
            throw new AssertionError("delivery arm");
        System.out.println(
                "Preflight "
                        + arm
                        + " count="
                        + first.received
                        + " budgetNs="
                        + first.requested
                        + " hash="
                        + first.delayHash
                        + " inline="
                        + first.inline);
        if (arm.equals("spring") && !Boolean.getBoolean("advisorVerified"))
            throw new AssertionError("advisor site");
        if (checkOnly) {
            Schedulers.shutdownNow();
            return;
        }
        Path out = Path.of(args[2]);
        CountDownLatch ready = new CountDownLatch(clients);
        left.set(clients);
        List<List<Trace>> all = new ArrayList<>();
        List<Thread> threads = new ArrayList<>();
        try (Recording jfr = new Recording()) {
            for (String s : List.of("jdk.JavaMonitorEnter", "jdk.ThreadPark", "jdk.GCPhasePause"))
                jfr.enable(s)
                        .withStackTrace()
                        .withThreshold(Duration.ofMillis(s.equals("jdk.ThreadPark") ? 50 : 1));
            jfr.enable("jdk.DataLoss");
            jfr.setToDisk(true);
            jfr.start();
            for (int i = 0; i < clients; i++) {
                final int slot = i;
                List<Trace> list = new ArrayList<>();
                all.add(list);
                Thread w =
                        Thread.ofPlatform()
                                .name("slot-" + i)
                                .unstarted(
                                        () -> runSlot(slot, clients, list, client, first, ready));
                threads.add(w);
                w.start();
            }
            var os =
                    (com.sun.management.OperatingSystemMXBean)
                            ManagementFactory.getOperatingSystemMXBean();
            if (!ready.await(5, TimeUnit.SECONDS)) throw new IllegalStateException();
            long wall = System.currentTimeMillis(),
                    base = System.nanoTime(),
                    cpu = os.getProcessCpuTime();
            go = base + 50 * NS;
            release.countDown();
            for (Thread w : threads) w.join();
            long end = System.nanoTime(), cpuEnd = os.getProcessCpuTime();
            jfr.stop();
            jfr.dump(out.resolve("recording.jfr"));
            if (failed.get() != null) throw new AssertionError(failed.get());
            if (left.get() != 0) throw new AssertionError("unfinished");
            // Only the common interior is used to classify JFR events.
            long lo = 0, hi = Long.MAX_VALUE;
            try (var f = new PrintWriter(Files.newBufferedWriter(out.resolve("streams.csv")))) {
                f.println(
                        "slot,round,start,end,ns,requested,late_ns,max_late_ns,setup_ns,rearm_ns,tail_ns,late10,late50,arms,callbacks,tokens,delay_hash,first_inline,first_timer,first_delivery,min_timer,max_timer");
                for (var list : all) {
                    lo = Math.max(lo, list.get(WARM).begin);
                    hi = Math.min(hi, list.get(WARM + MEASURED - 1).finish);
                    for (var trace : list) f.println(trace.row());
                }
                if (f.checkError()) throw new IOException("incomplete stream output");
            }
            if (hi <= lo) throw new AssertionError("no aligned interior");
            String stats =
                    """
                arm=%s
                slots=%d
                wall=%d
                base=%d
                end=%d
                lo=%d
                hi=%d
                cpuNanos=%d
                warm=%d
                measured=%d
                validated=true
                """
                            .formatted(
                                    arm,
                                    clients,
                                    wall,
                                    base,
                                    end,
                                    lo,
                                    hi,
                                    cpuEnd - cpu,
                                    WARM,
                                    MEASURED);
            Files.writeString(out.resolve("status.txt"), stats);
            System.out.println(stats);
        } finally {
            Schedulers.shutdownNow();
        }
    }
}
