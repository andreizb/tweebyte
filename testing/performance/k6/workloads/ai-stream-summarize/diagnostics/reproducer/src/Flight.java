import jdk.jfr.consumer.*;

import java.io.*;
import java.nio.file.*;
import java.util.*;

/** Count whole thresholded events on timer threads in the common interior. */
public class Flight {
    static String trace(RecordedEvent e) {
        if (e.getStackTrace() == null) return "";
        StringBuilder b = new StringBuilder();
        for (var f : e.getStackTrace().getFrames()) {
            var m = f.getMethod();
            if (m != null)
                b.append(m.getType().getName()).append(".").append(m.getName()).append(";");
        }
        return b.toString();
    }

    public static void main(String[] args) throws Exception {
        try (var dest = new PrintWriter("analysis/jfr.csv");
                var examples = new PrintWriter("analysis/stacks.txt")) {
            dest.println(
                    "id,loss,truncated,submit_n,submit_ns,submit10_n,submit10_ns,onnext_n,prior_parallel_n,other_timer_entry_n,iterator50_n,iterator50_ns,slot_ids,gc1_n,gc1_ns,start_margin_ms,end_margin_ms");
            for (String d : args) {
                var dir = Path.of(d);
                String id = dir.getFileName().toString();
                var info = new Properties();
                try (var in = Files.newInputStream(dir.resolve("status.txt"))) {
                    info.load(in);
                }
                // Align the millisecond wall clock to the midpoint of its tick.
                long off =
                        1000000 * Long.parseLong(info.getProperty("wall"))
                                - Long.parseLong(info.getProperty("base"))
                                + 500000;
                long lo = Long.parseLong(info.getProperty("lo")),
                        hi = Long.parseLong(info.getProperty("hi"));
                long min = Long.MAX_VALUE,
                        max = 0,
                        loss = 0,
                        trunc = 0,
                        n = 0,
                        ns = 0,
                        n10 = 0,
                        ns10 = 0,
                        onnext = 0,
                        other = 0,
                        prior = 0,
                        it = 0,
                        itns = 0,
                        gc = 0,
                        gcns = 0;
                Set<Long> slots = new HashSet<>();
                try (var f = new RecordingFile(dir.resolve("recording.jfr"))) {
                    while (f.hasMoreEvents()) {
                        var e = f.readEvent();
                        String kind = e.getEventType().getName();
                        if (kind.equals("jdk.DataLoss")) loss++;
                        long start =
                                e.getStartTime().getEpochSecond() * 1000000000L
                                        + e.getStartTime().getNano()
                                        - off;
                        long dt = e.getDuration().toNanos();
                        min = Math.min(min, start);
                        max = Math.max(max, start + dt);
                        if (start < lo || start + dt > hi) continue;
                        if (kind.equals("jdk.GCPhasePause")) {
                            gc++;
                            gcns += dt;
                            continue;
                        }
                        var t = e.getThread();
                        if (t == null || t.getJavaName() == null) continue;
                        String name = t.getJavaName();
                        if (name.startsWith("parallel-") && kind.equals("jdk.JavaMonitorEnter")) {
                            String s = trace(e);
                            if (e.getStackTrace() == null || e.getStackTrace().isTruncated())
                                trunc++;
                            if (s.startsWith(
                                            "reactor.core.scheduler.BoundedElasticScheduler$BoundedScheduledExecutorService.submit;")
                                    && s.contains("Schedulers.workerSchedule;")
                                    && s.contains("MonoDelay$MonoDelayRunnable.run;")) {
                                if (n == 0) examples.println(id + " " + name + " " + s);
                                n++;
                                ns += dt;
                                if (dt >= 10000000) {
                                    n10++;
                                    ns10 += dt;
                                }
                                if (s.contains("FluxPublishOn$")
                                        && s.contains("Subscriber.onNext;")) onnext++;
                                var owner = e.getThread("previousOwner");
                                if (owner != null
                                        && owner.getJavaName() != null
                                        && owner.getJavaName().startsWith("parallel-")) prior++;
                            } else other++;
                        }
                        if (kind.equals("jdk.ThreadPark") && name.startsWith("slot-")) {
                            if (e.getStackTrace() == null || e.getStackTrace().isTruncated())
                                trunc++;
                            String s = trace(e);
                            if (s.contains("BlockingIterable$SubscriberIterator.hasNext;")) {
                                if (it == 0) examples.println(id + " " + name + " " + s);
                                it++;
                                itns += dt;
                                slots.add(t.getJavaThreadId());
                            }
                        }
                    }
                }
                dest.printf(
                        Locale.ROOT,
                        "%s,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d%n",
                        id,
                        loss,
                        trunc,
                        n,
                        ns,
                        n10,
                        ns10,
                        onnext,
                        prior,
                        other,
                        it,
                        itns,
                        slots.size(),
                        gc,
                        gcns,
                        (lo - min) / 1000000,
                        (max - hi) / 1000000);
            }
        }
    }
}
