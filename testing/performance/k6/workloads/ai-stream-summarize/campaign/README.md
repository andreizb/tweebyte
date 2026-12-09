# Standard AI-streaming campaign

One command runs the whole campaign on **one Mac, native-local only**: host JVMs, host k6, host Postgres/Redis/Vault
and, for the live probe only, Qwen3.5-4B-MLX-4bit served on the same Mac by `mlx_lm.server`. There is no Docker on the
measured path and no remote inference; the preflight refuses both, with no override. Re-running the same command
resumes the campaign.

The small pilot is a separate definition (`pilot.json`, campaign id `tweebyte-pilot-v1`) with its own directory. Its
runs never enter the standard campaign.

## Mac runbook

All commands run from the repository root. Results go to
`testing-results/performance/k6/ai-streaming-campaigns/<campaign id>/`.

For the exact article revisions and actual tool versions, see [testing/RESULTS.md §4](../../../../../RESULTS.md#4-ai-streaming-results).
The ordinary runner's software defaults below are not necessarily the pins from the measured
article. Use a clean checkout of the recorded revision for each group, and record the actual
binary/version. Start timed runs in interactive Terminal.app with AdGuard, Ollama, OpenCode,
and unrelated workloads closed. Do not start the runs via launchd or agent shells.

### 0. Host preparation (every session)

```bash
sudo sysctl -w kern.ipc.somaxconn=4096        # resets at reboot; the preflight refuses < 4096
export K6_BIN=/path/to/k6                     # set explicitly to k6 2.4.0 for the measured article setup
export AI_JAVA_HOME=/path/to/jdk-21           # Temurin 21.0.13.1 for the measured article setup
export LIVE_LLM_MODEL=/path/to/Qwen3.5-4B-MLX-4bit   # the pinned model directory (see "Pins" below)
export LIVE_LLM_BASE_URL=http://127.0.0.1:8081
export LIVE_LLM_MAX_TOKENS=200
```

Native-local infra needs `initdb pg_ctl pg_isready createdb psql postgres redis-server redis-cli vault` on PATH
(`deployment/local/local-infra.sh`), plus `lsof`, `curl`, `python3` and Maven.

#### Temporary ephemeral-port control

`kern.ipc.somaxconn=4096` controls the listen backlog, not the client source-port range.
Record the current normal and high ranges and the TCP MSL settings using the read-only commands in
[host preparation](../../../../README.md#load-tool-execution-modes). Do not change them during a measured run.
If the local generator is transport-limited, test a wider range in an isolated run with the same workload
and offered rate. For a Mac with both lower bounds initially at `49152` and upper bounds at `65535`:

```bash
# With the campaign stopped; run only for the separate control.
sudo sysctl -w net.inet.ip.portrange.first=32768 net.inet.ip.portrange.hifirst=32768
sysctl net.inet.ip.portrange.first net.inet.ip.portrange.hifirst
# After the control, restore the actual values recorded before changing them.
sudo sysctl -w net.inet.ip.portrange.first=49152 net.inet.ip.portrange.hifirst=49152
```

The isolated 650 requests/s control eliminated address-allocation errors with the wider range, but
still failed transport validation: dial and request timeouts and dropped arrivals remained. The source range
is therefore not a sufficient correction and is not a requirement for the campaign. Do not silently change
kernel settings in the runner. Preserve prior attempts, record effective transport settings per run segment,
and restore the original listen backlog separately after all benchmark runs.

### 1. Model server and the Qwen smoke check

For the December article setup use `REALISM_MLX_LM_VERSION=0.32.2` and confirm MLX
0.32.5, Transformers 5.26.0 and the model digest before use. The ordinary launcher default
below is 0.31.3. Never count well-framed handoff EOF as verified model completion.

```bash
./testing/performance/k6/workloads/ai-stream-summarize/realism-backend.sh up --port 8081
./testing/performance/k6/workloads/ai-stream-summarize/realism-backend.sh status --json
python3 testing/performance/k6/workloads/ai-stream-summarize/campaign/live_smoke.py \
  --out testing-results/performance/k6/live-smoke
```

`realism-backend.sh up` creates `deployment/.venv-realism` with `mlx-lm==0.31.3` on first use (pip resolves `mlx` and
`transformers` once; keep the same venv for the pilot and the campaign), binds 127.0.0.1 only, starts `mlx_lm.server`
with `--decode-concurrency 8 --prompt-concurrency 8 --chat-template-args '{"enable_thinking": false}'` and writes a
launch receipt. `live_smoke.py` checks, with a handful of requests and no load: loopback URL, model directory equal to
the repository pin, the model port owned by a host process (lsof), `GET /v1/models`, and one streamed chat completion
with content deltas and `[DONE]`. A reasoning-only stream fails with the `enable_thinking` hint. It writes
`live-smoke.json` (versions, model revision, served ids, `http_ttfb_ms`, `first_content_ms`). Leave the server
running: the campaign preflight requires it at every start and resume of a definition that has live runs. It idles
during the mock boots, which run first.

### 2. Dry runs of both definitions (nothing starts, no load)

```bash
AI_DRY_RUN=1 AI_DRY_RUN_STRICT=1 ./testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign
AI_CAMPAIGN_CONFIG=pilot AI_DRY_RUN=1 AI_DRY_RUN_STRICT=1 ./testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign
```

For the article revision, use the checked-in locked grids instead of the exploratory defaults.
Set these from the repository root before both the strict dry run and the real campaign:

```sh
campaign_dir="$PWD/testing/performance/k6/workloads/ai-stream-summarize/campaign"
export AI_CAMPAIGN_CONFIG=standard AI_CAMPAIGN_ID=tweebyte-article-final-v1
export AI_POOL_SWEEP_FILE="$campaign_dir/pool-sweep.locked.json"
export AI_TRANSITION_FILE="$campaign_dir/transition.locked.json"
export KEEP_RAW=1
```

With the native live-probe environment set as above, this plan has 496 runs, including 11 live probes.
Do not reuse pilot or exploratory results in this campaign. The final W1 pinned pool-800 grid includes
150/160/170/180/190/200/250 requests/s; the interior points locate degradation rather than assuming
the cutoff from the scout.


Each prints the run counts, the proposed transition rates and repeat counts, every cell shared between groups,
the rate collisions, the time estimate, the full run list, the preflight and the runtime environment it would
record, and writes `plan.jsonl`, `plan.tsv`, `plan.summary.txt`, `plan.transition.tsv`, `plan.reuse.tsv`,
`plan.reuse-map.tsv` and `plan.collisions.tsv`. With `AI_DRY_RUN_STRICT=1` it exits 2 when a required input is
missing. Expected warnings until step 4: unlocked pool-sweep rates, proposed transition points, the W2 T=200 rate
collision, provisional live settings and the unknown historical live settings.

### 3. Pilot (28 runs, 7 boots, about 2.7 h; 3.1 h conservative)

```bash
AI_CAMPAIGN_CONFIG=pilot caffeinate -dimsu ./testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign
```

It covers all three arms with the standard protocol: each workload at both ends of its historical H1 bracket on
MVC-pinned, MVC-handoff and WebFlux (W0 210/225, W1 200/210, W2 125/150; T=400, n=1), a T=200 and a T=800 spot check
of the pool knee (W1 100 and 400 rps on MVC-pinned), one buffered W1 run per stack (MVC-pinned and WebFlux at
100 rps, the standard buffered probe's rep 1, run in each stack's T=400 boot), and the live probe with every prompt
size on both stacks. The buffered runs check that the server's `X-Tweebyte-TTFT-Ms` header reaches `cells.csv` as a
number (`ttft_p99_mean`).

### 4. Lock the pilot inputs, then commit

* `transition.json`: write the explicit `rates` per workload and set `"locked": true`.
* `pool-sweep.json`: explicit rates for every workload and pool, `"locked": true` (resolve the W2 T=200 collision).
* `campaign.json` `probe_live`: confirm or change the endpoint, `rates`, `warmup_s`, `main_s` and
  `default_live_max_tokens`, then remove `provisional`.

Commit before step 5. The code fingerprint covers the working tree, so a campaign started before the commit cannot
resume after it.

### 5. Full campaign (487 runs as proposed today, 11 boots, about 46.6 h; 53.4 h conservative)

```bash
caffeinate -dimsu ./testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign
```

### 6. Resume

Run the same command again. Runs recorded ok with the same code, configuration and environment are skipped;
missing and failed runs get a new attempt directory. Runs that already used `AI_MAX_ATTEMPTS` (default 2) attempts
are reported exhausted and are not retried until the cause is fixed and the limit is raised:

```bash
AI_MAX_ATTEMPTS=3 caffeinate -dimsu ./testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign
```

`run.sh campaign` exits 0 when every planned run is recorded ok, 4 when the campaign is INCOMPLETE, 1 when it
stopped (preflight, infrastructure failure, code/configuration/environment conflict), and 2 for a strict dry run with
a missing input.

## What it runs

The 108 primary cells are the baseline (W0/W1/W2 x 18 rates x MVC-pinned and WebFlux) with their historical
repetitions. Other groups add cells around them.

| Group (label `<id>.<group>`) | Runs | Content | Source |
|---|---|---|---|
| `primary` | 217 | MVC-pinned 82 and WebFlux 82: the 108 cells, n=5 on the knee cells (W0 210/225, W1 190/200/210, W2 125/150), n=1 elsewhere. MVC-handoff 53: the complete W0 grid with the same repetitions, W1 190/200/210/225, W2 125/150/175 | RESULTS.md 4.2/4.3, `full-current` pins: T=400, Q=4000, abort, 150 tokens, W0 ITL 11 ms, 20 s ramp, 60 s warmup, 180 s main, VUs 15000/30000 |
| `transition` | 130 | matched MVC-pinned/WebFlux points around each H1 transition, n=5 per arm and rate (below) | `transition.json` (proposed, lock after the pilot) |
| `probe-output` | 12 | W1, tokens 64/150/400 x 100/200/400 rps, n=1, both stacks; the 150-token cells reuse primary rep 1 | RESULTS.md 4.4 |
| `probe-buffered` | 18 | W1 buffered, 100/200/400 rps, n=3, both stacks | RESULTS.md 4.5 |
| `pool-sweep` | 99 | MVC-pinned at T=200/400/800, W0/W1/W2, 5 bracket rates per knee, n=3; 11 of the 15 T=400 cells reuse primary or transition runs | `pool-sweep.json` (unlocked, lock after the pilot) |
| `probe-live` | 11 | the rebuilt live prompt-length probe (below) | RESULTS.md 4.6 |

Total 487 runs in 11 JVM boots. The longest boots are MVC-pinned T=400 (168 runs, 16.1 to 18.4 h) and WebFlux T=400
(156 runs, 14.9 to 17.1 h). The campaign does not run `full-current` (540 runs) and has no log-normal load A/B.

### Transition points

H1 is the first rejection-free point where p99(MVC) / p99(WebFlux) > 5 in the 180 s main phase. `transition.json`
proposes, per workload, every 5 rps of the historical bracket at T=400 (RESULTS.md 4.3: the last rate with ratio <= 5
and the first rejection-free rate with ratio > 5) plus one rate beyond each end, on MVC-pinned and WebFlux, n=5:

| Workload | Historical bracket | Proposed rates | Shared with primary (already n=5) |
|---|---|---|---|
| W0 | 210 (1.13x) to 225 (8.51x) | 205, 210, 215, 220, 225, 230 | 210, 225 |
| W1 | 200 (4.54x) to 210 (9.18x) | 195, 200, 205, 210, 215 | 200, 210 |
| W2 | 125 (1.11x) to 150 (9.28x) | 120, 125, 130, 135, 140, 145, 150, 155 | 125, 150 |

n=5 matches the historical knee cells; a two-sided Mann-Whitney U test needs at least 4 runs per arm before p < 0.05
is possible. After the pilot write explicit rates and set `locked: true`. A locked file without rates for a workload,
or with a rate listed twice, refuses to plan. A locked rate that is a primary n=1 cell is topped up: primary rep 1 is
reused and reps 2 to 5 run under `transition`. The primary cell keeps n=1.

### One execution, several labels

A run measures one configuration and protocol: every field that changes what is measured (workload, arm, transport,
rate, pool, queue, policy, tokens, prompt, backend, phases, VUs, JVM flags, calibration). The group and label are
not part of it. Each (configuration and protocol, repetition) runs once:

* groups are served in the order `primary`, `transition`, `probe-output`, `probe-buffered`, `pool-sweep`, `probe-live`;
* the first group that needs a cell runs reps 1..n under its own label;
* a later group that needs the same cell reuses reps 1..n and runs only the missing repetitions;
* every reused run is aliased into the other label (`plan.reuse-map.tsv`), and the Java ingest
  (`--campaign-aliases`) counts it in each label's cell;
* the same cell requested twice by one group (a rate listed twice) refuses to plan.

W1 and W2 requests never send the W0-only `/mock-stream` parameters (`mock_tokens`, `mock_itl_ms`), so those fields do
not distinguish W1/W2 protocols. The probes set `mock_itl_ms=40` (as `run.sh output-token-scout` did), so each reuse
that ignored it is reported. W0 always keeps both fields.

In the standard plan 29 cells are shared, 85 runs count in more than one label (99 alias rows), and nothing is
run twice:

* 12 transition bracket ends: the primary knee cells;
* 6 `probe-output` 150-token cells: primary W1 100/200/400 rep 1 (`mock_itl_ms` ignored);
* 11 `pool-sweep` T=400 cells: primary W1 190/200/210 and W2 125/150, and transition W0 205/215/230 and W2
  130/140/145.

Every decision, with its source runs and reason, is in `plan.reuse.tsv` and the dry-run output.

### Rate collisions

Unlocked pool-sweep rates are `round_5(knee x {0.90, 0.95, 1.00, 1.05, 1.10})` with `knee = T / E[residency]`
(E: W0 1.84 s, W1 2.0 s, W2 2.9 s). At W2 T=200 the factors 1.00 and 1.05 both round to 70 rps, so that cell has the
4 distinct rates 60, 65, 70, 75 instead of 5. The collision is never dropped silently: it is printed by the dry run
and the preflight and written to `plan.collisions.tsv`. A locked file lists explicit rates, and a rate listed twice in
a locked file refuses to plan:

```json
{ "locked": true, "rates": { "W2": { "200": [60, 65, 70, 75, 80], "400": [125, 130, 140, 145, 150], "800": [250, 260, 275, 290, 305] } } }
```

(the example shows one workload; a locked file needs every workload and pool). `AI_POOL_SWEEP_FILE=<path>` and
`AI_TRANSITION_FILE=<path>` point at operator copies.

### Live probe (rebuilt natively)

RESULTS.md 4.6 retains one or two runs per stack and prompt size: short 2 MVC / 2 WebFlux, medium 2 / 2, long 1 / 2,
11 runs. The command that produced them is not recoverable, and the older section 5.13 realism subset was a Docker
experiment, so this is a rebuilt native-local probe, not a reproduction of the old setup:

| Setting | Value | Status |
|---|---|---|
| endpoint | W1 `POST /tweets/ai/users/<bench user>/conversations/<fresh uuid>/summarize`, `Accept: text/event-stream`, body `{"prompt": <prompts.json short/medium/long>}`; tweet-service streams from `LIVE_LLM_BASE_URL/v1/chat/completions` | provisional |
| offered rate | 2 rps (constant arrival), identical on both stacks | provisional |
| phases | ramp 20 s, warmup 30 s, quiet gap 60 s, main 60 s, drain up to 60 s | provisional |
| max tokens | 200 (`LIVE_LLM_MAX_TOKENS`) | provisional |
| order | short, then medium, then long; MVC-pinned and WebFlux only (never handoff) | fixed |
| server | `mlx_lm.server` 0.31.3, decode/prompt concurrency 8, `enable_thinking=false` | pinned |

Not recorded in RESULTS.md 4.6, so **unknown**: the historical endpoint, offered rate, warmup and main durations, max
tokens, k6 VUs and timeout, mlx-lm version and flags, and why long/MVC kept one run.

`analysis/live-probe.csv` records each live run's exact protocol and result: endpoint, offered rate, warmup and main
seconds, attempts, validated completions (in main and in drain), failures by class, indeterminate and interrupted
counts, success E2E p50/p99 and `http_ttfb_p50_ms` / `http_ttfb_p99_ms`. k6's first-byte time (`timings.waiting`) is
**HTTP TTFB, a proxy for TTFT**: the server can commit headers before the first token.

## Pins

| Pin | Value | Enforced by |
|---|---|---|
| topology | native-local; Docker k6, `TOPOLOGY` other than native-local and non-loopback `LIVE_LLM_BASE_URL` are refused | preflight (no override switch) |
| host listeners | tweet-service, user-service, Postgres 54321-54323, Redis 63790, Vault 8200 and, on live boots, the model port must be host processes, not Docker's forwarder | `lsof`, every boot |
| k6 | 1.7.1 | preflight |
| JDK | 21 | preflight |
| calibration | `calibration.json` sha256 `bd67945e..` | preflight |
| model | `mlx-community/Qwen3.5-4B-MLX-4bit`, revision `32f3e8ec..`, `model.safetensors` and `config.json` sha256 as in `testing/performance/README.md` | preflight (hashes the files) and `live_smoke.py` |
| mlx-lm | 0.31.3 (a venv with another version is refused) | `realism-backend.sh` |
| runtime environment | below | `plan.py env`, every start and resume |

The first real run records `environment.json`: OS version and build, CPU, memory, JDK, Maven, k6, Postgres, Redis,
Vault, curl, Python and, when the definition has live runs, mlx-lm, mlx, transformers, the model path, the model
revision, the served model ids and the server launch receipt. Every later start compares the pinned keys (OS version and build, CPU, memory, JDK,
Maven, k6, Postgres, Redis, Vault; plus mlx-lm, mlx, transformers and model revision while live runs are pending) and
refuses to continue on a change (`environment.history.jsonl` keeps every check). The model revision is the Hugging
Face snapshot commit, or a digest of the metadata files and of every file's name and size for a copied directory.
It is also part of the live runs' resume fingerprint.

## Completeness

A campaign is complete only when **every** planned run is recorded ok. `plan.py status` (written to `status.txt` at
the end and on every stop) prints the counts, one `complete:` or `INCOMPLETE:` line, and the runs and cells that keep
it incomplete; it exits 4 when incomplete. `status.cells.tsv` lists every (label, cell) with its required and ok
repetitions; a run shared by two labels counts in both, so one exhausted shared run leaves both cells incomplete. An
incomplete campaign is still analysed, but `analysis/INCOMPLETE` marks the outputs as partial and
`analysis/COMPLETENESS.txt` carries the status.

## Evidence model

Per run (`<c>_<i>.*` inside `runs/<run_id>/attempt-<n>/results_*/`):

| File | Content |
|---|---|
| `<c>_<i>.txt` | k6 summary JSON, `schema: 2` |
| `<c>_<i>_outcomes.jsonl.gz` | one **payload-free** record per request: start/end epoch ms, duration, status, outcome class, event counts, completion phase. Scenario window headers carry the exact main-window start. |
| `<c>_<i>_prom.csv` | spec-driven scrape (`lib/prom_metrics.tsv`, 55 columns) with absolute `ts_ms`; absent series are empty cells |
| `<c>_<i>_resources.csv` | CPU/heap, sampled from the **main** window (it used to start during warmup). `NaN` = unavailable: a failed scrape, or a scrape without the series (a missing `jvm_memory_*{area="heap"}` series is `NaN`, never 0 MB) |
| `<c>_<i>_validation.txt` | cell status, k6 exit code, readiness detail and the post-run dependency check |
| `provenance.json` | run id, workload, arm, rate, pool, rep, phase durations, command, code and config fingerprints, host, JVM options, live-probe metadata |

`ledger.jsonl` (campaign level, append-only) has one line per attempt. Nothing is deleted: failed, quarantined and
interrupted attempts keep their directories.

`runs.csv` and `cells.csv` write numbers with a decimal point whatever the JVM locale, so a Mac set to a
decimal-comma region produces the same files. A metric without samples is an empty cell, never 0: TTFT without a
parseable value, CPU or heap without a sample (`cpu_*`, `heap_*`; `resource_samples` counts the CPU samples).

### TTFT and E2E by transport

| Transport | TTFT (`ttft_*`) | E2E (`e2e_*`, `success_*`) |
|---|---|---|
| SSE | k6 first-byte time (`timings.waiting`): HTTP TTFB, a proxy for TTFT | client-measured request duration |
| buffered | the server's `X-Tweebyte-TTFT-Ms` header (`Locale.ROOT` on both stacks since #70 `b67e05c`); a missing or unparseable header leaves TTFT empty, and the zero-token sentinel `-1.000` only comes with an empty body, which is `incomplete` and never in success statistics | client-measured request duration; the `X-Tweebyte-E2E-Ms` header is not read |

The k6 summary records the basis as `ttft_basis` (`http_ttfb_proxy` or `x_tweebyte_ttft_ms_header`).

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

### Figures

`analysis/figures-draft/` (`gen-figures.py`) has one figure family per configuration: workload, transport,
calibration, campaign label, **pool size**, tokens, prompt and backend, so the pool sweep's T=200/400/800 cells are
never joined into one line. `p99_ratio_*.png` draws the H1 line at 5.0, labelled "H1 threshold (MVC/WebFlux p99
ratio > 5)". The attribution summary is a separate command; its labels carry the full cell configuration and every
aggregate covers the main window only:

```bash
python3 testing/performance/k6/workloads/ai-stream-summarize/analysis/gen-attribution-figures.py \
  --results-root <campaign dir>/runs --out-dir <campaign dir>/analysis/attribution \
  --summary-out <campaign dir>/analysis/attribution-summary.csv --rps <rate to plot>
```

## Server evidence (final MVC metric contract)

Confirmed against the backend of PR #70 (`experiment/mvc-async-comparator`, first at `b18b57c`, now at `b67e05c`;
neither the drain race fix `3544950` nor the `Locale.ROOT` buffered header fix `b67e05c` changes a metric). This
campaign branch changes no backend file. The offline tests exercise the series against mocked scrapes
(`fixtures/prom/`, generated by `fixtures/make_prom_fixtures.py` to match the revision's pinned exposition lines).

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

### Boot preflight

* **MVC**: `tweebyte_pool_dispatch_mode_info{mode}` must be 1 for the expected mode at **every** boot, or the arm is not measured.
  Missing contract series (terminal, residency, busy) only warn, so the run proceeds and reports them unavailable.
* **WebFlux**: verified separately on `tweebyte_reactive_inflight_streams`. No MVC series (dispatch mode, pool gauges, terminal
  counters) is required there.
* **Native listeners**: every measured port must be served by a host process (see Pins); Docker's forwarder refuses the boot.
* The flag lives only in `campaign/arms.json`: `-Dapp.concurrency.stream.dispatch-mode=handoff` for `async-handoff`; `pinned` stays the
  default and passes no flag. The mailbox (`app.concurrency.stream.mailbox-capacity`, default 32) is not set by the campaign.

## Resume rules

* A run is identified by a stable id, e.g. `primary.W1.async-handoff.sse.r200.p400.k150.canonical.mock.n3`.
* Each run records the **code fingerprint** (`git HEAD` plus a digest of tracked changes and untracked files) and the
  **config hash** (every field that changes what is measured, plus the calibration, k6 and URL pins). Live runs also hash
  `LIVE_LLM_MODEL`, `LIVE_LLM_BASE_URL` and the model revision; mock runs do not read them, so changing the live endpoint
  never invalidates recorded mock runs, while recorded live runs then conflict instead of being reused.
* Resume executes only runs that are missing or failed/quarantined/interrupted, up to `AI_MAX_ATTEMPTS` (default 2); then
  they are reported `exhausted`. A run recorded `ok` with matching code and config is never repeated.
* If any recorded run has different code or config, or a pinned runtime version changed, the runner **stops** and asks
  for a new `AI_CAMPAIGN_ID`. Evidence is never overwritten and never mixed.
* `campaign-definition.json` ties a directory to one definition: the pilot and the standard campaign never share one.
* Every attempt gets a new `attempt-<n>` directory. Ingest takes only attempts with `status: ok`.

## Infrastructure failures stop the campaign

A measured outcome never stops the campaign: HTTP 4xx/5xx, truncated 200s (`incomplete`) and `TRANSPORT_LIMITED`
cells under load are recorded and the next run starts. An **infrastructure failure** stops it before the next run:

* k6 exits non-zero (`k6_exit_code` in `<c>_<i>_validation.txt`; the AI script defines no thresholds, so load never causes it);
* `run_bench.sh` exits non-zero;
* the readiness gate fails (`READINESS_FAIL`, with `readiness_detail`);
* connections are refused (`CONTAMINATED`);
* an `OK` cell lacks its summary or raw outcome log;
* a scoped dependency is down after the run (`dependency_post_check=FAIL`).

Scoped dependencies keep a dead dependency from passing as saturation. W2 runs check user-service's tool user
(`GET /users/summary/<bench user>` returns 200 with the expected user name) and live runs check the model server
(`GET /v1/models` returns 200), each only where the workload needs it. The check runs before the run (waiting up to
`AI_DEPENDENCY_WAIT_SECS`, default 60 s; a failure is `READINESS_FAIL`) and again after it.

The attempt is recorded `failed` (`quarantined` for `CONTAMINATED`) with the reason in the ledger note, its artifacts
stay in place, `status.txt` is written, and the exit trap stops the managed stack and infra. Re-running the same
command resumes: runs recorded `ok` are skipped and the failed run gets a new attempt.

## Campaign preflight

Before anything starts: the pins above (topology, k6, JDK, calibration, model files), Maven or a built analysis jar,
`kern.ipc.somaxconn >= 4096` and `lsof` on macOS, and for live runs `LIVE_LLM_BASE_URL` (loopback grammar),
`LIVE_LLM_MODEL` (exists and matches the pin) and a reachable model server. Warnings list unlocked or proposed rates,
rate collisions, provisional live settings and unknown historical settings. Per boot: effective pool, queue, policy,
tokens and backend, the native listeners and, for MVC, the dispatch mode.

## Tests (no load, no stack)

```bash
W=testing/performance/k6/workloads/ai-stream-summarize
node --test $W/test/sse-contract.test.mjs
k6 run $W/test/validator-selftest.k6.js
bash $W/test/test_prom_preflight.sh           # boot gates, metric extraction, native listener check (fake lsof)
bash $W/test/test_campaign_status.sh          # ok/failed/quarantined, infrastructure stops, dependency checks
python3 $W/campaign/test_plan.py              # manifest, transition points, reuse, collisions, pins, completeness
bash $W/test/test_live_smoke.sh               # the Qwen smoke check against the fixture's OpenAI endpoints
bash $W/test/test_figures_mixed_arm.sh        # figure grouping, H1 line, attribution over the main window
# the real execute/resume loop on an 11-run fixture matrix (about 3.5 min): injected k6 exit, dead tool user before
# and during a run, saturation, exhausted run -> exit 4 INCOMPLETE, then resume to complete
K6_BIN="$(command -v k6)" bash $W/test/test_campaign_loop.sh
python3 $W/fixtures/smoke_run_bench.py --k6 "$(command -v k6)" --out-dir /tmp/rb-smoke
# buffered TTFT/E2E headers and heap samples through real k6 + script.js + ingest/report in a ro-RO JVM (about 1.5 min)
python3 $W/test/test_buffered_report.py --k6 "$(command -v k6)" --out-dir /tmp/buffered-report
python3 testing/performance/lib/tests/test_resource_sampler.py   # both drivers: missing heap series -> NaN / "-", not 0
(cd $W/analysis && mvn -B -Dmaven.repo.local=/tmp/tweebyte-m2 test)
```

## Mac pilot: one valid W2 stream and one truncated HTTP 200

```bash
K6_BIN=/opt/homebrew/bin/k6 ./testing/performance/k6/workloads/ai-stream-summarize/fixtures/pilot_w2_proof.sh /tmp/w2-pilot
```

It runs the real `script.js` in k6 against a loopback fixture (one request per case), then the real Java ingest and
report, then asserts on the exported `runs.csv`/`cells.csv` that only the valid stream has success statistics.

### Article handoff completion (30 runs, separate evidence)

Run only after the original article campaign's timed runs and postprocessing exit.
This adds 14 previously unplanned W1 rates, 15 previously unplanned W2 rates, and
W1/190 repetition 1 (the original attempts stopped before load). Preserve all
previous valid outcomes. The supplement has its own output directory and ledger;
do not copy attempts between ledgers. Join accepted results by workload, arm,
protocol, rate and repetition for figures, checking for duplicates. Report the
supplement's launch date/order and commit alongside the original evidence.

Use the same native Mac toolchain, kernel settings, quiet host and Terminal.app
launch as the original. Do not execute from an agent or while the original is
running. The original source SHA is `2a7d9ac596dd974d516f5650d8532222909884bc`;
the supplement changes only the planner selector, config and documentation.
Use the checked-in wrapper below. A dry run performs no timed benchmark.

```bash
./testing/performance/k6/workloads/ai-stream-summarize/campaign/run-handoff-completion.zsh --dry-run /absolute/path/to/original-campaign-dir
./testing/performance/k6/workloads/ai-stream-summarize/campaign/run-handoff-completion.zsh /absolute/path/to/original-campaign-dir
```

W0 handoff/650 is not part of this supplement. Do not connect its p99 across
an invalid attempt. If a later load-generator control changes the VU or network
settings, first establish that it sustains 650 intended arrivals/s across the
180-second main window without missing arrivals or transport contamination. Use
matched baseline arms under the same settings before drawing a comparison, and
report any changed protocol. If it remains transport-limited, retain the target
and the failure reason but leave p99 unplotted.
