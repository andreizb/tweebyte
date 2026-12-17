# AI streaming benchmark result replay

Regenerate tables and plots from the checked-in derived measurements. This is a
**read-only analysis**, not a performance run. It does not start k6, databases,
application services or a model server.

For the separate pool-size, residency and delivery scheduler comparisons, see the
[diagnostic data, offline summary and JVM reproducer](../diagnostics/README.md).

Use Python 3.11 or later. From the repository root, create a virtual environment
and install the plotting dependency. The replay was checked with Python 3.15.2
and Matplotlib 3.11.2.

```bash
python3 -m venv .venv-replay
.venv-replay/bin/python -m pip install -r testing/performance/k6/workloads/ai-stream-summarize/replay/requirements.txt
.venv-replay/bin/python testing/performance/k6/workloads/ai-stream-summarize/replay/replay.py --out testing-results/streaming-replay
```

Choose a new or empty output directory. CSV values are exact at their displayed
precision. Rendering can vary with platform/font versions. The replay checks every
plotted cell's displayed p99, non-success share, selected count, and diagnostic
status against [RESULTS.md](../../../../../RESULTS.md#43-primary-results-w0-w1-and-w2).

| Output | Data used |
| --- | --- |
| Latency/outcome panels and `plotted-points.csv` | `primary-grid.csv` selects exact batch/run/attempt IDs in `selected-runs.csv` and `overload-outcomes.csv`. |
| Primary latency, capacity, high-load outcome tables | Selected p99 values, launch/outcome counts, completion rates and residency. |
| Worker occupancy | `occupancy-counters.csv`: counter deltas and observation spans per selected run. |
| Pool-size, output-length, buffered controls | Selected records with the corresponding workload, group and settings. |
| Live framing | Two retained framing summaries, not a model-quality or capacity measure. |
| Topology | Schematic of the documented native benchmark configuration, not measured data. |

The primary p99 is the mean of per-run success-only p99s, not the p99 of a pooled
request distribution. Non-success share uses launched starts, not scheduled load.
Transport-limited cells are diagnostic. The retained pooled-cohort summary is a
separate input, not a pooled percentile reconstructed from the per-run p99s.

Inputs under `data/` are derived rows and counter deltas only. Batch labels are
aliases for disambiguating selected runs; the files do not contain raw logs or
per-request outcomes. Some probes start from already reduced summaries. To make
new measurements, use the [streaming benchmark runbook](../campaign/README.md).
