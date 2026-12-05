# Standard AI-streaming campaign

One command runs the whole updated campaign. Re-running the same command resumes it.

```bash
# verify first: exact run list + estimated time, nothing started, no load generated
AI_DRY_RUN=1 ./testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign

# run everything (wrap unattended runs in `caffeinate -dimsu` on macOS)
./testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign
```

The dry run writes `plan.jsonl` (every run with its command, fingerprints and phase durations), `plan.tsv`
and `plan.summary.txt` under `testing-results/performance/k6/ai-streaming-campaigns/<AI_CAMPAIGN_ID>/`.
It is for verification and safe resume, not a workflow: the operator never assembles a run list or picks
groups. Legacy profiles (`one-day-current`, `pilot`, `smoke`, ...) are unchanged.

## What it runs

| Group (campaign label suffix) | Content | Source of the settings |
|---|---|---|
| `primary` | W0, W1, W2 on original MVC (`async-pinned`) and WebFlux (`reactive`), 18 rates, historical repetitions: 5 on the knee cells (W0 210/225, W1 190/200/210, W2 125/150), 1 elsewhere | RESULTS.md 4.2/4.3 and the `full-current` pins (T=400, Q=4000, abort, 150 tokens, W0 ITL 11 ms, 20 s ramp, 60 s warmup, 180 s main, VUs 15000/30000) |
| `primary` (arm `async-handoff`) | complete historical W0 grid with the same rates and repetitions, plus W1 190/200/210/225 and W2 125/150/175 with the baseline's repetitions at each rate | new; `-Dapp.concurrency.stream.dispatch-mode=handoff` |
| `probe-output` | W1, tokens 64/150/400, rps 100/200/400, 1 rep, both stacks | RESULTS.md 4.4 (the retained table is W1 only, although `output-token-scout` also lists W2) |
| `probe-buffered` | W1 buffered, rps 100/200/400, 3 reps, both stacks | RESULTS.md 4.5 |
| `pool-sweep` | MVC T=200/400/800, W0/W1/W2, 5 rates bracketing each knee, 3 reps | new; rates in `pool-sweep.json` |
| `probe-live` | W1/W2 x short/medium/long prompt x rps 2/5/10, 3 reps, 30 s warmup, 60 s main, both stacks | **script defaults** (`realism-live`): RESULTS.md 4.6 records prompt, stack and n only, not rates or workloads |

It does not run `full-current` (540 runs) and has no log-normal load A/B. Each group has its own campaign
label (`<id>.<group>`), and the analysis cell key also carries tokens, prompt, backend, transport, pool and
dispatch mode, so groups and arms never pool.

### Pool sweep: lock the rates after the pilot

`pool-sweep.json` ships **unlocked** candidates derived as `knee x {0.90, 0.95, 1.00, 1.05, 1.10}` with
`knee = T / E[residency]` (E: W0 1.84 s, W1 2.0 s, W2 2.9 s, from the T=400 knees in RESULTS.md). After the pilot,
write explicit rates and lock the file; a locked file with a missing workload/pool refuses to plan:

```json
{ "locked": true, "rates": { "W1": { "200": [90, 100, 110], "400": [190, 200, 210], "800": [390, 400, 410] } } }
```

`AI_POOL_SWEEP_FILE=<path>` points at an operator copy. Only the baseline MVC arm is swept by default; add
`"async-handoff"` to `arms` once its knee is known (bracketing needs a known knee).

## Evidence model

Per run (`<c>_<i>.*` inside `runs/<run_id>/attempt-<n>/results_*/`):

| File | Content |
|---|---|
| `<c>_<i>.txt` | k6 summary JSON, `schema: 2` |
| `<c>_<i>_outcomes.jsonl.gz` | one **payload-free** record per request: start/end epoch ms, duration, status, outcome class, event counts, completion phase. Scenario window headers carry the exact main-window start. |
| `<c>_<i>_prom.csv` | spec-driven scrape (`lib/prom_metrics.tsv`, 55 columns) with absolute `ts_ms`; absent series are empty cells |
| `<c>_<i>_resources.csv` | CPU/heap, sampled from the **main** window (it used to start during warmup) |
| `provenance.json` | run id, workload, arm, rate, pool, rep, phase durations, command, code and config fingerprints, host, JVM options, live-probe metadata |

`ledger.jsonl` (campaign level, append-only) has one line per attempt.

### Success means a validated stream

HTTP 200 is not success. `lib/sse-contract.js` is the single validator, imported by `script.js` (and by the
Node and k6 self-tests). Outcome classes: `success`, `indeterminate`, `incomplete` (a 200 that failed the contract:
short or long stream, partial last event, missing/duplicate/misordered tool event, wrong content type, empty),
`http_4xx`, `http_5xx`, transport classes (`dial_timeout`, `req_timeout`, `conn_reset`, `eof`, ...), `cancelled`.
Mock cells assert the exact event count (`tokens_per_response`; W0 `mock_tokens`) and, for W2, one
`[tool:<user>]` event after exactly `tool-call-after-tokens` (75) token events, with at least one token after it.
For W2 with `tokens_per_response <= 75` no tool event is expected, matching both controllers.

Live backend: the model owns the count, so a stream is `success` with basis `clean-termination` (valid framing,
at least one token, clean end, W2 tool order valid when present) and `indeterminate` when completion cannot be
determined (W2 stream too short to exercise the tool). The live probe is refused on the handoff arm.

### Phases

`ramp (20 s) + warmup (60 s)` | quiet gap = `gracefulStop` (60 s) | **main** (180 s) | drain = up to `gracefulStop` after main.

| Quantity | Population | Column |
|---|---|---|
| offered/attempted rate | iterations **started** in main / main seconds | `attempted_rps` |
| successful steady-state completions per second | validated successes that **finished inside** the main window / main seconds | `success_completion_rps` |
| success latency | validated successes **started** in main, including those that finish in drain (so the slow tail is not censored) | `success_*` |
| drain | started in main, finished after main end | `drain_done`, `drain_success_done` |
| interrupted | started in main, killed at `gracefulStop` | `interrupted_main` (latency is right-censored) |

`success_completion_rps` is below `attempted_rps` even on a healthy cell by about residency / main, because the
pipeline is empty when main opens. That is a definition, not a loss. Failures, rejects, cancellations, drops and
interrupted requests are all preserved.

From the same validated-success population the export keeps count, mean, p50/p95/p99/p999, max, and counts
strictly above 30 s and 45 s (`success_*`, `pooled_*`).

### Statistics labels

* `e2e_p99_mean` (alias `p99_of_runs_mean`) is the **mean of per-run p99s**; its CI is a bootstrap over those runs.
* `pooled_p99`, `pooled_mean`, `pooled_max`, `pooled_gt30/45` are the exact statistics of **all validated successes pooled**
  across the cell's runs. They need every run's raw log (`pooled_basis` says otherwise); there is no pooled CI.
* The bootstrap is seeded: `--seed` (default 20261205) combined with the cell key. Same input, same report.
* Mann-Whitney U gates every verdict. Welch is reference only. Handoff is compared with `reactive` and with
  `async-pinned` at the same pool.
* Legacy runs have none of the new fields; they export empty cells and `evidence_level=legacy-summary`.

## Server evidence (final MVC metric contract)

Confirmed against the backend revision `b18b57c` (`experiment/mvc-async-comparator`, PR #70). This campaign branch is
stacked on that commit and changes no backend file, so a checkout of it runs the contract below. The offline tests
exercise the series against mocked scrapes (`fixtures/prom/`, generated by `fixtures/make_prom_fixtures.py` to match
the revision's pinned exposition lines).

| Series (Prometheus name) | Labels | Used for |
|---|---|---|
| `tweebyte_pool_dispatch_mode_info` | `mode="pinned\|handoff"`; **only the configured mode exists** | MVC boot gate: the expected mode must read exactly 1 and the other must not |
| `tweebyte_stream_terminal_total` | `workload="w0\|w1\|w2"`, `arm`, `outcome="completed\|failed\|cancelled\|rejected"`; 24 series registered at 0 | **server evidence**: counted once per stream after its final active slice |
| `tweebyte_stream_worker_residency_seconds_count` / `_sum` | same labels | mean residency of **completed** streams only |
| `tweebyte_pool_worker_busy_seconds_total` | none | mean occupied workers and utilization |

Rules the analysis follows:

* **Matching labels.** A run reads only its own `workload` and `arm`, and `outcome="completed"` for residency. Other
  workloads, the other arm and other outcomes are separate columns and are never summed in. The summary's `quantile=` and
  `_max` series are never read, and quantiles are never averaged.
* **Server evidence is not client evidence.** `srv_term_completed` (server) and `main_success_done` /
  `client_success_in_span` (validated client streams) are separate columns. "completed" means the server finished writing and
  called `SseEmitter.complete()`; it does not prove the client received the body. A server-minus-client difference is
  therefore reported (`reconcile_diff`, `reconcile_status`), not hidden. Under handoff a write rejected after the 200 shows as
  server `rejected` and client `incomplete`.
* **One scrape-aligned span.** All server deltas of a run use the first scrape at or after the main start to the last scrape at or
  before the main end. The span is never wider than main, so streams that terminate in drain are not counted into main.
  Counters are not interpolated. The client's validated completions are counted over the **same** span.
  Tolerance is `max(5, 0.5%, 2 x flowing rate x 50 ms)` for clock skew.
* **Residency** = `delta(sum) / delta(count)` over that span for `outcome="completed"`. Cell level is `sum(delta sum) / sum(delta count)`,
  never a mean of per-run means. Statuses: `ok`; `unavailable-zero-completed` (delta count is 0, so the mean is undefined: not 0,
  not NaN); `unavailable-missing`; `unavailable-counter-reset`.
* **Counter reset or missing.** A decrease anywhere inside the span (even if the counter climbed back above its old value) is
  `counter-reset`; an absent or blank endpoint is `missing`. The delta is never guessed.
* **Busy seconds** are pool-wide worker time. `delta / elapsed seconds` = mean occupied workers (`mean_occupied_workers`);
  divided by the scraped `tweebyte_pool_max_size` gauge = `worker_utilization`. It is **never** divided by completed streams and is
  never a residency. `tweebyte_pool_tasks_completed` counts executor tasks (one handoff stream runs many) and is never read as
  throughput; no evidence column derives from it.
* **What is unavailable, and why** (each has a status column; nothing is invented):

| Case | Status |
|---|---|
| WebFlux terminal / residency / busy (the reactive stack emits none) | `unavailable-reactive` |
| WebFlux W0 reconciliation (no server terminal series at all) | `unavailable-reactive-w0` |
| `/buffered` (no stream tracker; busy time still exists) | `unavailable-buffered`, reconciled on `ai_e2e` instead |
| async run without a recorded dispatch mode | `unavailable-no-dispatch-mode` |
| backend without the contract (pre-patch) | `unavailable-missing` |
| JVM restart inside the window | `unavailable-counter-reset` |
| poller died / no prom timestamps | `unavailable-sparse-prom(...)`, `unavailable-legacy-prom-no-ts` |

Reconciliation basis is `stream_terminal.completed` for MVC SSE (W0 included). Where that is unavailable and the workload is
W1/W2 it falls back to the pre-existing `tweebyte_ai_e2e_seconds_count{outcome="success"}`, labelled `reconcile_basis=ai_e2e.success`.

### Preflight

* **MVC**: `tweebyte_pool_dispatch_mode_info{mode}` must be 1 for the expected mode at **every** boot, or the arm is not measured.
  Missing contract series (terminal, residency, busy) only warn, so the run proceeds and reports them unavailable.
* **WebFlux**: verified separately on `tweebyte_reactive_inflight_streams`. No MVC series (dispatch mode, pool gauges, terminal
  counters) is required there.
* The flag lives only in `campaign/arms.json`: `-Dapp.concurrency.stream.dispatch-mode=handoff` for `async-handoff`; `pinned` stays the
  default and passes no flag. The mailbox (`app.concurrency.stream.mailbox-capacity`, default 32) is not set by the campaign.

## Resume rules

* A run is identified by a stable id, e.g. `primary.W1.async-handoff.sse.r200.p400.k150.canonical.mock.n3`.
* Each run records the **code fingerprint** (`git HEAD` plus a digest of tracked changes and untracked files) and the
  **config hash** (every field that changes what is measured, plus the calibration, k6 and URL pins). Live runs also hash
  `LIVE_LLM_MODEL` and `LIVE_LLM_BASE_URL`; mock runs do not read them, so changing the live endpoint never invalidates
  recorded mock runs, while recorded live runs then conflict instead of being reused.
* Resume executes only runs that are missing or failed/quarantined/interrupted, up to `AI_MAX_ATTEMPTS` (default 2); then
  they are reported `exhausted`. A run recorded `ok` with matching code and config is never repeated.
* If any recorded run has different code or config, the runner **stops** and asks for a new `AI_CAMPAIGN_ID`. Evidence is
  never overwritten and never mixed.
* Every attempt gets a new `attempt-<n>` directory. Ingest takes only attempts with `status: ok`.

## Infrastructure failures stop the campaign

A measured outcome never stops the campaign: HTTP 4xx/5xx, truncated 200s (`incomplete`) and `TRANSPORT_LIMITED`
cells under load are recorded and the next run starts. An **infrastructure failure** stops it before the next run:
k6 exits non-zero (`k6_exit_code` in `<c>_<i>_validation.txt`; the AI script defines no thresholds, so load never
causes it), `run_bench.sh` exits non-zero, the readiness gate fails, connections are refused (`CONTAMINATED`), or an
`OK` cell lacks its summary or raw outcome log. The attempt is recorded `failed` (`quarantined` for `CONTAMINATED`)
with the reason in the ledger note, its artifacts stay in place, `status.txt` is written, and the exit trap stops the
managed stack and infra. Re-running the same command resumes: runs recorded `ok` are skipped and the failed run gets
a new attempt.

## Preflight

Fails before anything starts: calibration sha256 pin, k6 version pin (1.7.1), JDK/Maven, `kern.ipc.somaxconn >= 4096` on
macOS, and for the live group `LIVE_LLM_BASE_URL` (loopback grammar), `LIVE_LLM_MODEL` (path exists) and a reachable model
server. Per boot: effective pool/queue/policy/tokens/backend and, for MVC, the dispatch mode.

## Tests (no load, no stack)

```bash
node --test testing/performance/k6/workloads/ai-stream-summarize/test/sse-contract.test.mjs
k6 run testing/performance/k6/workloads/ai-stream-summarize/test/validator-selftest.k6.js
bash testing/performance/k6/workloads/ai-stream-summarize/test/test_prom_preflight.sh
bash testing/performance/k6/workloads/ai-stream-summarize/test/test_campaign_status.sh
python3 testing/performance/k6/workloads/ai-stream-summarize/campaign/test_plan.py
# real execute/resume loop on a 9-run fixture matrix (about 2.5 min): injected k6 exit, saturation, resume
K6_BIN="$(command -v k6)" bash testing/performance/k6/workloads/ai-stream-summarize/test/test_campaign_loop.sh
python3 testing/performance/k6/workloads/ai-stream-summarize/fixtures/smoke_run_bench.py --k6 "$(command -v k6)" --out-dir /tmp/rb-smoke
(cd testing/performance/k6/workloads/ai-stream-summarize/analysis && mvn -B -Dmaven.repo.local=/tmp/tweebyte-m2 test)
```

## Mac pilot: one valid W2 stream and one truncated HTTP 200

```bash
K6_BIN=/opt/homebrew/bin/k6 ./testing/performance/k6/workloads/ai-stream-summarize/fixtures/pilot_w2_proof.sh /tmp/w2-pilot
```

It runs the real `script.js` in k6 against a loopback fixture (one request per case), then the real Java ingest and
report, then asserts on the exported `runs.csv`/`cells.csv` that only the valid stream has success statistics.
