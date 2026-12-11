// AI streaming benchmark — open-loop arrival rate over the AI endpoints.
// Sweep axis 1: target arrival rate (RPS) × thread-pool-size.
//
// All AI endpoints live under the hierarchical prefix
//   /tweets/ai/users/{userId}/conversations/{conversationId}
// {userId} is the seeded benchmark user (USER_ID); {conversationId} is a fresh
// UUID per iteration so each request opens a distinct conversation.
//
// Env knobs:
//   WORKLOAD: W0 | W1 | W2 (default W1)
//     W0  → GET  .../mock-stream (non-AI streaming baseline)
//     W1  → POST .../summarize   (pure chat streaming)
//     W2  → POST .../summarize-with-tool (mid-stream UserClient call — H1 surface)
//   TRANSPORT: sse | buffered (default sse)
//     sse      → streaming endpoint (as above)
//     buffered → .../buffered (REST control for W1)
//   CANCEL_RATE: 0.0..1.0 fraction of requests to abort mid-stream (default 0.0)
//   TARGET_RPS: arrival rate (default 100)
//   USER_ID: seeded benchmark user UUID used as the {userId} path segment; the W2
//            tool call fetches this user (default 00000000-0000-0000-0000-000000000001)
//   TOKENS_PER_RESPONSE: app's configured mock output count (recorded as metadata; W1/W2)
//   PROMPT_VARIANT: label for the prompt sent (canonical|short|medium|long; default canonical)
//   AI_BACKEND_TAG: mock|live, recorded as ai_backend so mock and live cells never pool
//   RUN_ID / DISPATCH_MODE / REP: campaign identity recorded in the summary (metadata only)
//   TOOL_AFTER_TOKENS: app.ai.tool-call-after-tokens (default 75), W2 tool-order contract
//   TOOL_USER: expected user name inside the W2 `[tool:<name>]` event (default benchmark_user)
//   RAW_OUTCOMES: 1 (default) logs one payload-free JSON record per request via console.log;
//                 run_bench.sh captures it with `k6 --console-output` as <c>_<i>_outcomes.jsonl
//
// Success means a VALIDATED complete stream (lib/sse-contract.js), never HTTP 200 alone.
// Phases: attempts are counted by START; successful completions/s by FINISH inside the main
// window; requests finishing after the main window are drain and never inflate main completions.
//
// Uses ramping-arrival-rate → constant-arrival-rate (open-loop).
// Do NOT switch to constant-vus (closed-loop invalidates H1 claims).

import http from 'k6/http';
import exec from 'k6/execution';
import { sha256 } from 'k6/crypto';
import { Trend, Counter } from 'k6/metrics';
import { expectationFor } from './lib/sse-contract.js';
import {
  classifyOutcome, completionPhase, buildRecord, OUTCOMES, FAILURE_OUTCOMES,
} from './lib/outcome.js';

const gatewayHeaders = __ENV.TWEEBYTE_GATEWAY_TOKEN ? { Authorization: 'Bearer ' + __ENV.TWEEBYTE_GATEWAY_TOKEN } : {};
const BASE_URL = __ENV.BASE_URL || 'http://localhost:9092';
const WORKLOAD = (__ENV.WORKLOAD || 'W1').toUpperCase();
const TRANSPORT = (__ENV.TRANSPORT || 'sse').toLowerCase();
const POOL_SIZE_TAG = __ENV.POOL_SIZE_TAG || '';
const STACK_TAG = __ENV.STACK_TAG || '';
const REJECT_POLICY_TAG = __ENV.REJECT_POLICY_TAG || '';
const CALIBRATION_TAG = __ENV.CALIBRATION_TAG || 'mock-defaults';
const CAMPAIGN = __ENV.CAMPAIGN || 'ad-hoc';
const CANCEL_RATE = Number(__ENV.CANCEL_RATE || 0.0);
const TARGET_RPS = Number(__ENV.TARGET_RPS || __ENV.CONCURRENCY || 100);
const WARMUP_SECS = __ENV.WARMUP_SECS || '60s';
const DURATION = __ENV.DURATION || '180s';
const RAMP_SECS = __ENV.RAMP_SECS || '20s';
const GRACEFUL_STOP = __ENV.GRACEFUL_STOP || '60s';
const PROMPT = __ENV.PROMPT || (
  'You are an assistant summarizing a user\'s recent activity on a microblogging ' +
  'platform. Review the context below and write a concise, friendly recap. Over the ' +
  'past week this user published several short posts about distributed systems, ' +
  'reactive programming, and a weekend hiking trip. They replied to threads debating ' +
  'database connection pooling, liked posts about Kubernetes operators from accounts ' +
  'they follow, and retweeted an article on event-loop concurrency. Identify the ' +
  'dominant themes, note which people they interacted with most, call out any shift ' +
  'in tone from technical to personal, and suggest two or three topics they might ' +
  'post about next. Keep the summary under one hundred words and write in a warm, ' +
  'encouraging voice.'
);
// Default to the UUID seeded by ai-streaming/prepare.py so direct invocations
// (without the run_bench.sh wrapper) don't 404 on W2 tool calls. run_bench.sh
// seeds this same id before launching k6; for a hand-run, run `prepare.py seed`.
const USER_ID = __ENV.USER_ID || '00000000-0000-0000-0000-000000000001';
const MOCK_TOKENS = Number(__ENV.MOCK_TOKENS || 150);
const MOCK_ITL_MS = Number(__ENV.MOCK_ITL_MS || 40);
// Descriptive variant label so W0-equal (short ITL, ~same residency as W1) is never
// confused with the legacy W0-long (150×40≈6s) in machine-readable output. Defaults
// are derived when unset: W0 with itl≤20ms → W0-equal, else W0-long; W1/W2 → workload id.
const WORKLOAD_VARIANT = __ENV.WORKLOAD_VARIANT || (
  WORKLOAD === 'W0' ? (MOCK_ITL_MS <= 20 ? 'W0-equal' : 'W0-long') : WORKLOAD
);
// Output-token / prompt / backend metadata recorded in the summary JSON so the
// analysis pipeline can separate cells along these axes. These are RECORDED, not
// enforced, by k6: TOKENS_PER_RESPONSE mirrors the app's app.ai.mock.tokens-per-response
// (the W1/W2 mock chat output count — the app, not k6, produces the chunks), PROMPT_VARIANT
// labels which prompt was sent, and AI_BACKEND tags mock vs the live mlx_lm.server backend.
const TOKENS_PER_RESPONSE = Number(__ENV.TOKENS_PER_RESPONSE || 150);
const PROMPT_VARIANT = __ENV.PROMPT_VARIANT || 'canonical';
const AI_BACKEND = (__ENV.AI_BACKEND_TAG || 'mock').toLowerCase();
const RUN_ID = __ENV.RUN_ID || '';
const DISPATCH_MODE = __ENV.DISPATCH_MODE || '';
const REP = __ENV.REP || '';
const TOOL_AFTER_TOKENS = Number(__ENV.TOOL_AFTER_TOKENS || 75);
const TOOL_USER = __ENV.TOOL_USER || 'benchmark_user';
const RAW_OUTCOMES = (__ENV.RAW_OUTCOMES || '1') !== '0';
const REQ_TIMEOUT = __ENV.REQ_TIMEOUT || '60s';
const PREALLOC_VUS = Number(__ENV.PREALLOC_VUS || Math.max(100, TARGET_RPS * 5));
const MAX_VUS = Number(__ENV.MAX_VUS || PREALLOC_VUS * 3);

// Valid combos: W0 × sse, W1 × {sse, buffered}, W2 × sse.
// - W2 + buffered: refused because W2 measures a mid-stream tool call;
//   collapsing the stream into a buffered REST response defeats the measurement.
// - W0 + buffered: refused because W0 is the pure non-AI streaming baseline
//   (.../mock-stream). It has no buffered counterpart endpoint, so the
//   combination is invalid — refuse it explicitly rather than silently falling
//   through to the SSE endpoint and emitting rows tagged transport=buffered
//   that actually exercise SSE.
if (WORKLOAD === 'W2' && TRANSPORT === 'buffered') {
  throw new Error(
    'WORKLOAD=W2 is incompatible with TRANSPORT=buffered. W2 measures a mid-stream tool call; ' +
    'a buffered response has no stream to interrupt. Use {W0,W1} with buffered for the REST control, ' +
    'or keep W2 on TRANSPORT=sse.'
  );
}
if (WORKLOAD === 'W0' && TRANSPORT === 'buffered') {
  throw new Error(
    'WORKLOAD=W0 is incompatible with TRANSPORT=buffered. W0 is the non-AI mock-stream baseline ' +
    '(.../mock-stream); there is no buffered counterpart endpoint. Use W1 for buffered REST control.'
  );
}

// Steady-state metrics — emitted ONLY from the `main` scenario so warmup ramp samples (cold JIT,
// lazy class loading, unsteady arrivals) never leak into the reported statistics.
//
// Populations (all counted by where the request STARTED unless noted):
//   ai_e2e_ms / ai_ttft_ms   validated successes started in main (finish may be in drain, so slow
//                            requests are NOT censored out of the tail)
//   ai_e2e_failed_ms         every failure (incomplete 200, 4xx/5xx, transport): kept separate so
//                            reject-policy 5xx never compress success p99
//   ai_attempts              iterations STARTED in main (offered/attempted rate numerator);
//                            incremented at start, so requests killed at gracefulStop still count
//   ai_main_success_done     successes that FINISHED inside the main window (steady-state
//                            completions/s numerator); ai_drain_success_done finished in drain
const ttft = new Trend('ai_ttft_ms', true);
const e2e = new Trend('ai_e2e_ms', true);
const e2eFailed = new Trend('ai_e2e_failed_ms', true);
const reqCount = new Counter('ai_requests');
const errCount = new Counter('ai_errors');
const cancelCount = new Counter('ai_cancels');
const dropCount = new Counter('ai_dropped_arrivals');
const attemptCount = new Counter('ai_attempts');
const mainDone = new Counter('ai_main_done');
const mainSuccessDone = new Counter('ai_main_success_done');
const drainDone = new Counter('ai_drain_done');
const drainSuccessDone = new Counter('ai_drain_success_done');
const gt30 = new Counter('ai_success_gt_30s');
const gt45 = new Counter('ai_success_gt_45s');
// One Counter per retained outcome class (started-in-main population).
const outcomeCounters = {};
for (const o of OUTCOMES) {
  outcomeCounters[o] = new Counter('ai_out_' + o);
}

const EXPECTATION = expectationFor({
  workload: WORKLOAD,
  transport: TRANSPORT,
  backend: AI_BACKEND,
  dispatchMode: DISPATCH_MODE,
  tokensPerResponse: TOKENS_PER_RESPONSE,
  mockTokens: MOCK_TOKENS,
  toolAfter: TOOL_AFTER_TOKENS,
  toolUser: TOOL_USER,
});

// Standard UUIDv4. Math.random is fine here — the conversationId is a path
// uniqueness token, not a secret. A fresh id per call makes every iteration a
// distinct conversation under the seeded user.
function uuidv4() {
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === 'x' ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function resolveCall() {
  // Every endpoint hangs off the hierarchical prefix. {userId} is the seeded
  // benchmark user so the W2 tool call resolves; {conversationId} is fresh per
  // iteration. W0/W1/buffered ignore both path vars server-side, but the real
  // prefix is what routes them to the controller at all.
  const base = `${BASE_URL}/tweets/ai/users/${USER_ID}/conversations/${uuidv4()}`;
  if (WORKLOAD === 'W0') {
    return {
      method: 'GET',
      url: `${base}/mock-stream?tokens=${MOCK_TOKENS}&itlMs=${MOCK_ITL_MS}`,
      body: null,
      headers: { Accept: 'text/event-stream' },
    };
  }
  const path = (WORKLOAD === 'W2')
    ? '/summarize-with-tool'
    : (TRANSPORT === 'buffered' ? '/buffered' : '/summarize');
  const accept = TRANSPORT === 'buffered' ? 'application/json' : 'text/event-stream';
  return {
    method: 'POST',
    url: `${base}${path}`,
    body: JSON.stringify({ prompt: PROMPT }),
    headers: {
      'Content-Type': 'application/json',
      Accept: accept,
    },
  };
}

function parseDurationSecs(s) {
  if (typeof s === 'number') return s;
  const m = /^([0-9]+)(s|m)?$/.exec(s || '0s');
  if (!m) return 0;
  const n = Number(m[1]);
  return (m[2] === 'm') ? n * 60 : n;
}

export const options = {
  discardResponseBodies: false,
  systemTags: ['status', 'method', 'name', 'group', 'scenario', 'check', 'error'],
  scenarios: {
    warmup: {
      executor: 'ramping-arrival-rate',
      startRate: Math.max(1, Math.floor(TARGET_RPS / 10)),
      timeUnit: '1s',
      preAllocatedVUs: Math.max(50, Math.floor(PREALLOC_VUS / 2)),
      maxVUs: MAX_VUS,
      stages: [
        { target: TARGET_RPS, duration: RAMP_SECS },
        { target: TARGET_RPS, duration: WARMUP_SECS },
      ],
      exec: 'hitWarmup',
      tags: { phase: 'warmup' },
      // Non-zero gracefulStop so long SSE requests in flight at the warmup→main
      // boundary aren't truncated; truncated tails would silently censor the
      // very latencies H1 needs.
      gracefulStop: GRACEFUL_STOP,
    },
    main: {
      executor: 'constant-arrival-rate',
      rate: TARGET_RPS,
      timeUnit: '1s',
      preAllocatedVUs: PREALLOC_VUS,
      maxVUs: MAX_VUS,
      duration: DURATION,
      // Push main start past the warmup drain window. k6's `gracefulStop`
      // lets warmup iterations finish but does NOT delay later scenarios —
      // long-running warmup SSE requests would otherwise still be consuming
      // tweet-service capacity during early-main p99 buckets and contaminate
      // overload cells. Adding GRACEFUL_STOP gives those iterations a quiet
      // gap to drain before the steady-state measurement window opens.
      startTime: `${parseDurationSecs(RAMP_SECS) + parseDurationSecs(WARMUP_SECS) + parseDurationSecs(GRACEFUL_STOP)}s`,
      exec: 'hit',
      tags: { phase: 'main' },
      gracefulStop: GRACEFUL_STOP,
    },
  },
  summaryTrendStats: ['count', 'min', 'avg', 'med', 'p(90)', 'p(95)', 'p(99)', 'p(99.9)', 'max'],
};

// Warmup invocations exercise the same endpoint and are logged (scenario 'w') so the raw record
// is complete, but they emit no Trend/Counter data: they never touch the per-cell statistics.
export function hitWarmup() {
  doRequest('w');
}

export function hit() {
  doRequest('m');
}

function logWindowOnce(scenario) {
  // One header per VU per scenario carrying the scenario's absolute start (epoch ms). The main
  // window is [t0, t0 + durationMs]; the ingester anchors prom/resource windows on it.
  if (!RAW_OUTCOMES || exec.vu.iterationInScenario !== 0) return;
  console.log(JSON.stringify({
    k: 'w', sc: scenario, t0: exec.scenario.startTime,
    dur_ms: parseDurationSecs(DURATION) * 1000,
    ramp_s: parseDurationSecs(RAMP_SECS), warm_s: parseDurationSecs(WARMUP_SECS),
    grace_s: parseDurationSecs(GRACEFUL_STOP),
  }));
}

function mainWindowEndMs() {
  return exec.scenario.startTime + parseDurationSecs(DURATION) * 1000;
}

function doRequest(scenario) {
  logWindowOnce(scenario);
  if (scenario === 'm') {
    attemptCount.add(1); // by START: counted even if the request is later killed at gracefulStop
  }
  const call = resolveCall();
  // k6 has no true mid-stream cancellation; emulate by using a very short timeout
  // on a configurable fraction of requests to force client-side abort.
  const shouldCancel = CANCEL_RATE > 0 && Math.random() < CANCEL_RATE;
  const params = {
    headers: { ...gatewayHeaders, ...call.headers },
    timeout: shouldCancel ? '100ms' : REQ_TIMEOUT,
    tags: { cancelled: shouldCancel ? 'true' : 'false' },
  };

  const started = Date.now();
  let res;
  if (call.method === 'GET') {
    res = http.get(call.url, params);
  } else {
    res = http.post(call.url, call.body, params);
  }
  const finished = Date.now();
  const observedMs = finished - started;

  // HTTP 200 alone is NOT success: validate the actual stream/body against the contract.
  const verdict = classifyOutcome({
    cancelled: shouldCancel,
    status: res.status,
    error: res.error || '',
    contentType: (res.headers && (res.headers['Content-Type'] || res.headers['content-type'])) || '',
    body: typeof res.body === 'string' ? res.body : '',
  }, EXPECTATION);

  const completion = completionPhase(scenario, finished, scenario === 'm' ? mainWindowEndMs() : 0);

  // TTFT: server header (buffered) else TTFB of the first data chunk (sse).
  const ttftHeader = res.headers && (res.headers['X-Tweebyte-Ttft-Ms'] || res.headers['X-Tweebyte-TTFT-Ms']);
  let ttftMs = null;
  if (ttftHeader) {
    ttftMs = Number(ttftHeader);
  } else if (TRANSPORT === 'sse' && res.timings && typeof res.timings.waiting === 'number') {
    ttftMs = res.timings.waiting;
  }

  if (RAW_OUTCOMES) {
    console.log(JSON.stringify(buildRecord({
      scenario, startMs: started, endMs: finished, status: res.status, outcome: verdict.outcome,
      why: verdict.why, basis: verdict.basis, events: verdict.events, tokens: verdict.tokens,
      tools: verdict.tools, toolIndex: verdict.toolIndex, completion, ttftMs,
      bytes: typeof res.body === 'string' ? res.body.length : 0, errorCode: res.error_code,
    })));
  }

  if (scenario !== 'm') {
    return;
  }

  // ---- main-scenario statistics (population: started in main) ----
  reqCount.add(1);
  outcomeCounters[verdict.outcome].add(1);
  if (completion === 'm') {
    mainDone.add(1);
  } else {
    drainDone.add(1);
  }

  if (verdict.outcome === 'cancelled') {
    // Emulated aborts land as status 0; never feed e2e so the headline isn't dragged down.
    cancelCount.add(1);
    return;
  }
  if (verdict.outcome === 'indeterminate') {
    // Completeness cannot be determined: not a success, not an error. Preserved separately.
    return;
  }
  if (FAILURE_OUTCOMES.indexOf(verdict.outcome) >= 0) {
    errCount.add(1);
    e2eFailed.add(observedMs);
    return;
  }

  // validated success
  if (completion === 'm') {
    mainSuccessDone.add(1);
  } else {
    drainSuccessDone.add(1);
  }
  e2e.add(observedMs);
  if (observedMs > 30000) gt30.add(1);
  if (observedMs > 45000) gt45.add(1);
  if (ttftMs !== null && !Number.isNaN(ttftMs)) {
    ttft.add(ttftMs);
  }
}

function cnt(data, name) {
  return data.metrics[name]?.values?.count ?? 0;
}

function trendStats(data, name) {
  const v = data.metrics[name]?.values;
  return {
    count: v?.count ?? 0,
    mean: v?.avg,
    p50: v?.['med'],
    p95: v?.['p(95)'],
    p99: v?.['p(99)'],
    p999: v?.['p(99.9)'],
    max: v?.max,
  };
}

export function handleSummary(data) {
  const dropped = data.metrics['dropped_iterations'];
  if (dropped && dropped.values && dropped.values.count) {
    dropCount.add(dropped.values.count);
  }
  const outcomes = {};
  for (const o of OUTCOMES) {
    outcomes[o] = cnt(data, 'ai_out_' + o);
  }
  const e2eStats = trendStats(data, 'ai_e2e_ms');
  const ttftStats = trendStats(data, 'ai_ttft_ms');
  const failedStats = trendStats(data, 'ai_e2e_failed_ms');
  const attempted = cnt(data, 'ai_attempts');
  const recorded = cnt(data, 'ai_requests');
  const summary = {
    schema: 2,
    workload: WORKLOAD,
    workload_variant: WORKLOAD_VARIANT,
    transport: TRANSPORT,
    cancel_rate: CANCEL_RATE,
    target_rps: TARGET_RPS,
    // W0 residency control (also recorded for W1/W2, where the mock ChatModel
    // owns timing and these only describe the W0 mock-stream query params).
    mock_tokens: MOCK_TOKENS,
    mock_itl_ms: MOCK_ITL_MS,
    // Output-token / prompt-length / backend axes. tokens_per_response is the app's
    // configured mock output count (W1/W2). prompt_approx_tokens is a chars/4 heuristic
    // (the mock does NOT scale TTFT with input tokens — this is metadata only; only the
    // live backend actually consumes the prompt length).
    tokens_per_response: TOKENS_PER_RESPONSE,
    prompt_variant: PROMPT_VARIANT,
    ai_backend: AI_BACKEND,
    prompt_chars: PROMPT.length,
    prompt_approx_tokens: Math.ceil(PROMPT.length / 4),
    prompt_sha256: sha256(PROMPT, 'hex'),
    tool_after_tokens: TOOL_AFTER_TOKENS,
    pool_size: POOL_SIZE_TAG,
    stack: STACK_TAG,
    dispatch_mode: DISPATCH_MODE,
    run_id: RUN_ID,
    rep: REP,
    reject_policy: REJECT_POLICY_TAG,
    calibration_tag: CALIBRATION_TAG,
    campaign: CAMPAIGN,
    phase_secs: {
      ramp: parseDurationSecs(RAMP_SECS),
      warmup: parseDurationSecs(WARMUP_SECS),
      graceful_stop: parseDurationSecs(GRACEFUL_STOP),
      main: parseDurationSecs(DURATION),
      main_start_offset: parseDurationSecs(RAMP_SECS) + parseDurationSecs(WARMUP_SECS)
        + parseDurationSecs(GRACEFUL_STOP),
    },
    // Legacy-compatible fields. `requests` = main-scenario requests that COMPLETED (started in
    // main); `errors` now also counts HTTP-200 streams that failed the contract.
    requests: recorded,
    errors: cnt(data, 'ai_errors'),
    cancels: cnt(data, 'ai_cancels'),
    dropped: dropped?.values?.count ?? 0,
    // Window-correct accounting (schema 2).
    attempted_main: attempted,
    interrupted_main: Math.max(0, attempted - recorded), // started in main, killed before finishing
    main_done: cnt(data, 'ai_main_done'),
    main_success_done: cnt(data, 'ai_main_success_done'),
    drain_done: cnt(data, 'ai_drain_done'),
    drain_success_done: cnt(data, 'ai_drain_success_done'),
    outcomes,
    // Classified failed population (transport vs application) — legacy shape.
    errors_by_type: {
      http_4xx: outcomes.http_4xx,
      http_5xx: outcomes.http_5xx,
      dial_timeout: outcomes.dial_timeout,
      req_timeout: outcomes.req_timeout,
      addr_unavail: outcomes.addr_unavail,
      conn_reset: outcomes.conn_reset,
      conn_refused: outcomes.conn_refused,
      eof: outcomes.eof,
      lgen: outcomes.lgen,
      other: outcomes.other,
      incomplete: outcomes.incomplete,
    },
    // The SAME validated-success population: count, mean, tail, max and the >30 s / >45 s counts.
    success: Object.assign({}, e2eStats, {
      gt_30s: cnt(data, 'ai_success_gt_30s'),
      gt_45s: cnt(data, 'ai_success_gt_45s'),
    }),
    ttft_ms: { p50: ttftStats.p50, p95: ttftStats.p95, p99: ttftStats.p99 },
    // For SSE ttft_ms is k6's timings.waiting: HTTP time to first byte, a PROXY for TTFT (the server may commit the
    // response headers before the first token). Buffered ttft_ms is the server's X-Tweebyte-TTFT-Ms header only (the
    // first byte of a buffered body arrives after the last token); a missing or unparseable header leaves it unavailable.
    // E2E is always the client-measured duration; the X-Tweebyte-E2E-Ms header is not read.
    ttft_basis: TRANSPORT === 'sse' ? 'http_ttfb_proxy' : 'x_tweebyte_ttft_ms_header',
    e2e_ms: { p50: e2eStats.p50, p95: e2eStats.p95, p99: e2eStats.p99, p999: e2eStats.p999 },
    e2e_failed_ms: {
      p50: failedStats.p50, p95: failedStats.p95, p99: failedStats.p99, count: failedStats.count,
    },
  };
  return { stdout: JSON.stringify(summary, null, 2) + '\n' };
}
