# Worker residency and token delivery

[Results](../../../../../RESULTS.md#47-worker-residency-and-token-delivery-diagnostics) · [Primary grid replay](../replay/README.md)

## Replay existing measurements

From the repository root with Python 3.11 or later, run the following command.
It reads the derived CSVs and prints the comparisons. It uses only the standard
library. It starts no services and makes no network requests.

```bash
python3 testing/performance/k6/workloads/ai-stream-summarize/diagnostics/summary.py
```

The [application rows](data/application.csv) are in execution order within each
study. Each row represents a fresh JVM setup. The studies used a 16-core M3 Max,
JDK 21, Spring AI 1.0.1, Reactor 3.6.8 and native HTTP to the MVC service. The
calibrated mock returned 150 tokens over SSE. A pinned worker consumed the stream
through a blocking iterator. W2 adds a lookup after token 75. The queue held
4,000 tasks with abort rejection. k6 used connection reuse, 20 s ramp, 60 s warmup,
60 s gap, 180 s main and up to 60 s drain. Rates below are offered requests/s.

| Rows | Comparison and inclusion |
| --- | --- |
| O1–O6, F1–F4 | W2/250 and W1/200 respectively. Pair within workload and block. The first block starts with 400 workers. Subsequent blocks alternate. |
| F5–F9 | W2 at 400 workers. Probes at 160 and 175 qualified, so a lower probe at 150 preceded the 125 control and 150 repeat. |
| P1–P8 | W1/200, wired remote generator first, then local. Both remote 400 attempts failed the driver gate. No complete placement contrast remains. |
| N1–N3 | W1/200 with identical tracing. Baseline 400, baseline 800, then 800 with inline delivery. One run per setting. |

Only the comparisons described here enter this summary. No rows are added to the
primary grid. Paired differences use 800 minus 400. Percentage changes use the
ratio of equal-weight run means. The few repetitions support descriptive comparisons.

**Counting.** Divide validated main finishes by 180. Main launches include boundary
starts and reconcile to validated main plus validated drain plus HTTP 5xx plus all
transport failures. There were no dropped or interrupted starts. The original driver
rejects more than 50 failures or more than 0.5% in its gated subset (timeouts, address
exhaustion and generator errors). Resets and EOFs remain in total transport even when
outside that subset. At 800 workers, local and remote server rates were 161.82 and
161.99/s respectively, with 13 and 329 transport failures over two attempts each.
Similar rates at one setting cannot establish placement equivalence.

**Server spans.** The first and last good scrapes within main define `span_s`.
Server rate is completed terminals divided by this span. Mean residency is the
worker timer sum divided by its count. Busy seconds divided by span and worker cap
give occupancy. Task exit credits the time, so short spans can slightly exceed 100%.
Queue depth is a sample mean. Admission deltas can differ from full-cohort HTTP 5xx.

**Saturation.** The W2 selection required valid runs, at least 175 s of interior
scrapes, at least 99.9% launch coverage and at most 0.1% transport failures. Occupancy
had to reach 95% overall and in each of the [last two minutes](data/saturation.csv)
with at least 56 s of observations per minute. Each minute also needed queue depth
of at least ten on 80% of scrapes or positive pool and admission rejection deltas
corroborated by main HTTP 5xx. The lowest qualifying probe and its repeat define
the operating point. The separate historical comparison reads the original
[primary inputs](../replay/data/selected-runs.csv). Both calculations divide 400 by
mean residency. Substituting operating-point residency is a retrospective check.

**Timing boundaries.** The [W2 cohorts](data/cohorts.csv) count complete streams
between idle boundaries, including drain. Each has 150 token sends, a tool event,
149 inter-token intervals and one recorded successful join per stream. The join
covers caller submission, queueing, HTTP and waiting. Failed or cancelled operations
have no separate duration. Inter-token intervals can include a preceding send.
Do not add those timers. The [W1 samples](data/samples.csv) cover complete sampled
main starts through drain. Time columns are means in ms per stream. Lateness is
the sum of time past each requested deadline until callback entry. Overlap with
earlier submissions on the same timer thread and with a waiting consumer describes
two views of that interval. Neither measures OS scheduling delay. In both files
`timerSubmit_n` counts whole-cohort JFR monitor entries lasting at least 10 ms
at bounded-elastic submission on parallel timer threads. It omits shorter waits.

## Check the standalone reproducer without measuring

The current harness checks Spring AI client 1.0.7 (AI107). For the exact
historical AI101 harness, use the [published snapshot](https://github.com/andreizb/tweebyte/tree/5ef4a201f08a99b441a805784c5e4e5c9c8f3a62/testing/performance/k6/workloads/ai-stream-summarize/diagnostics).
The checked-in measurements below are unchanged.

Use a JDK 21 with JFR, Maven 3 and Python 3.11+. This command resolves dependencies,
compiles in a temporary directory, checks the advisor call site and verifies all
150 ordered outputs on each of six paths using a synchronous token source. It
runs no delay timers, load loop or recording. Add `--offline` for a populated Maven cache.

```bash
python3 testing/performance/k6/workloads/ai-stream-summarize/diagnostics/reproducer/run.py check
```

## Collect new measurements explicitly

This separate command creates 12 sequential JVM trials with 800 platform-thread
consumers per JVM, a 4 GiB heap limit, 16 Reactor timer threads and a bounded-elastic
cap of 160. It needs sufficient thread and memory headroom. Choose a new output
directory. Per-stream traces and flight recordings remain local.

```bash
python3 testing/performance/k6/workloads/ai-stream-summarize/diagnostics/reproducer/run.py measure --out testing-results/token-delivery
```

The current trial order reverses in block two. R368 and R376 load
only Reactor Core 3.6.8 or 3.7.6 and Reactive Streams 1.0.4 alongside the harness
and instrumentation. AI107 resolves Spring AI client 1.0.7 with its declared
dependencies. The [historical trial order](data/standalone.csv) records AI101,
which used Spring AI client 1.0.1 and Reactor 3.7.6. The [agent](reproducer/src/Delivery.java)
checks the single scheduler factory call in `ChatModelStreamAdvisor.adviseStream`.
The bounded path retains the original bytecode. The other path replaces only
`Schedulers.boundedElastic()` with `Schedulers.immediate()`. The Reactor-only
[comparison](reproducer/src/Bench.java) makes the same choice at `publishOn`.

Each slot requests 142 ms initially and then 149 sequential delays of 12 ms with
every seventh reduced to 11 ms. Each stream must deliver all 150 tokens in order
and request 1,909 ms. Slot starts span one delay budget. Each slot warms for two
streams, measures four and supplies filler until every slot finishes its fourth.
`means.csv` uses only those four streams per slot. Stream time comprises setup,
requested delay, callback lateness, rearming and tail. The [JFR reader](reproducer/src/Flight.java)
uses whole events between the last slot's first measured start and the first slot's
fourth measured finish. Check `analysis/jfr.csv` for data loss and truncated stacks
before interpreting submission counts. Wall-clock alignment has millisecond precision.

An [earlier pilot](data/pilot.csv) used Spring AI 1.0.1 with Reactor 3.6.8 and
Spring Framework 6.1.11, plus a bounded Reactor-only control. Inline delivery was
slightly slower at 400 streams. The portable measurement command targets the later
six-path comparison at 800. These closed-concurrency timings cannot estimate
open-loop HTTP throughput. Inline delivery can move downstream work onto timer
threads and is a diagnostic intervention, not a production recommendation.
