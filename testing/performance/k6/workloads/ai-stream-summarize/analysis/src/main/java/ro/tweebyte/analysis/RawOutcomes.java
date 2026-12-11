package ro.tweebyte.analysis;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.zip.GZIPInputStream;

/**
 * Reader for the per-request raw record log written by script.js (one payload-free JSON object per
 * line: {@code k:"r"} request records, {@code k:"w"} scenario-window headers). Phase semantics:
 * {@code sc} = scenario the request STARTED in (w warmup, m main); {@code cp} = where it COMPLETED
 * (w, m = inside the main window, d = drain). Latency population = validated successes started in
 * main; steady-state completions = successes that FINISHED inside the main window.
 */
final class RawOutcomes {
    private static final ObjectMapper MAPPER = new ObjectMapper();

    long mainStartMs = -1;
    long mainDurMs = -1;
    int rampS = -1, warmS = -1, graceS = -1;
    /** Started in main, by outcome class. */
    final Map<String, Long> startedMain = new LinkedHashMap<>();
    /** Started in warmup, by outcome class (kept for whole-cell reconciliation). */
    final Map<String, Long> startedWarmup = new LinkedHashMap<>();
    long mainRecords;
    long mainDone;          // started in main, finished inside the main window
    long drainDone;         // started in main, finished after the main window closed
    long mainSuccessDone;
    long drainSuccessDone;
    long badLines;
    long records;
    final List<Double> successMs = new ArrayList<>();   // validated successes started in main
    final List<Double> failedMs = new ArrayList<>();    // failures started in main
    final Map<String, Long> incompleteWhy = new LinkedHashMap<>();
    /** Epoch-ms FINISH times of main-started requests, so the client can be counted over a server scrape span. */
    final List<Long> successEndMs = new ArrayList<>();
    final List<Long> incompleteEndMs = new ArrayList<>();

    long mainEndMs() {
        return mainStartMs < 0 || mainDurMs < 0 ? -1 : mainStartMs + mainDurMs;
    }

    double[] successDurations() {
        return successMs.stream().mapToDouble(Double::doubleValue).toArray();
    }

    /** Validated successes that FINISHED in (fromMs, toMs]: the client side of a server scrape span. */
    long successEndedIn(long fromMs, long toMs) {
        return successEndMs.stream().filter(e -> e > fromMs && e <= toMs).count();
    }

    long incompleteEndedIn(long fromMs, long toMs) {
        return incompleteEndMs.stream().filter(e -> e > fromMs && e <= toMs).count();
    }

    long startedMain(String outcome) {
        return startedMain.getOrDefault(outcome, 0L);
    }

    long startedWarmup(String outcome) {
        return startedWarmup.getOrDefault(outcome, 0L);
    }

    /** Sibling of a run .txt: {@code <stem>_outcomes.jsonl} or {@code .jsonl.gz}; null when absent. */
    static Path siblingOf(Path runTxt) {
        String s = runTxt.toString();
        if (!s.endsWith(".txt")) return null;
        String stem = s.substring(0, s.length() - 4);
        for (String ext : new String[]{"_outcomes.jsonl.gz", "_outcomes.jsonl"}) {
            Path p = Path.of(stem + ext);
            if (Files.exists(p)) return p;
        }
        return null;
    }

    static RawOutcomes read(Path file) throws IOException {
        RawOutcomes o = new RawOutcomes();
        InputStream in = Files.newInputStream(file);
        if (file.getFileName().toString().endsWith(".gz")) in = new GZIPInputStream(in);
        try (BufferedReader r = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
            String line;
            while ((line = r.readLine()) != null) {
                if (line.isEmpty() || line.charAt(0) != '{') continue;
                JsonNode n;
                try {
                    n = MAPPER.readTree(line);
                } catch (IOException e) {
                    o.badLines++;   // a killed run can leave a truncated last line
                    continue;
                }
                String kind = n.path("k").asText("");
                if ("w".equals(kind)) {
                    if ("m".equals(n.path("sc").asText()) && o.mainStartMs < 0) {
                        o.mainStartMs = n.path("t0").asLong(-1);
                        o.mainDurMs = n.path("dur_ms").asLong(-1);
                        o.rampS = n.path("ramp_s").asInt(-1);
                        o.warmS = n.path("warm_s").asInt(-1);
                        o.graceS = n.path("grace_s").asInt(-1);
                    }
                } else if ("r".equals(kind)) {
                    o.accept(n);
                }
            }
        }
        return o;
    }

    private void accept(JsonNode n) {
        records++;
        String sc = n.path("sc").asText();
        String outcome = n.path("o").asText("other");
        if ("w".equals(sc)) {
            startedWarmup.merge(outcome, 1L, Long::sum);
            return;
        }
        mainRecords++;
        startedMain.merge(outcome, 1L, Long::sum);
        boolean inMain = "m".equals(n.path("cp").asText());
        if (inMain) mainDone++; else drainDone++;
        double d = n.path("d").asDouble();
        long end = n.path("e").asLong(-1);
        if ("success".equals(outcome)) {
            successEndMs.add(end);
            successMs.add(d);
            if (inMain) mainSuccessDone++; else drainSuccessDone++;
        } else if (!"cancelled".equals(outcome) && !"indeterminate".equals(outcome)) {
            failedMs.add(d);
            if ("incomplete".equals(outcome)) {
                incompleteEndMs.add(end);
                incompleteWhy.merge(n.path("w").asText("unknown"), 1L, Long::sum);
            }
        }
    }
}
