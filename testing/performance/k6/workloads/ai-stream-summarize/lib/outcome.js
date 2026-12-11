// Per-request outcome classification and raw-record construction (pure, k6-independent).
//
// A request has exactly ONE retained outcome:
//   success        validated complete stream (see sse-contract.js); the ONLY outcome that
//                  feeds success latency statistics
//   indeterminate  HTTP 200 + clean end, but completeness cannot be determined (live W2 whose
//                  stream was too short to exercise the tool call); never a success
//   incomplete     HTTP 200 whose stream/body violates the contract ("truncated 200")
//   http_4xx / http_5xx                 application-level failure (incl. executor rejects)
//   dial_timeout req_timeout addr_unavail conn_reset conn_refused eof lgen other
//                  transport failures (status 0, or an error raised while reading a 200 body)
//   cancelled      deliberately aborted by CANCEL_RATE emulation
//
// Phases. `sc` is the scenario the request STARTED in ('w' warmup, 'm' main). `cp` is where it
// COMPLETED: 'w' (warmup scenario), 'm' (finished inside the main window) or 'd' (drain: finished
// after the main window closed). Offered/attempted rate is counted by START, successful
// steady-state completions per second by FINISH inside the main window, so a request started in
// main but completed in drain never inflates main-window completions.

import { expectationFor, validateResponse, VERDICT } from './sse-contract.js';

export const OUTCOMES = Object.freeze([
  'success', 'indeterminate', 'incomplete', 'http_4xx', 'http_5xx', 'dial_timeout',
  'req_timeout', 'addr_unavail', 'conn_reset', 'conn_refused', 'eof', 'lgen', 'other', 'cancelled',
]);

// Outcomes that count as failures (feed e2e_failed latency). cancelled and indeterminate are
// preserved but are neither success nor failure.
export const FAILURE_OUTCOMES = Object.freeze([
  'incomplete', 'http_4xx', 'http_5xx', 'dial_timeout', 'req_timeout', 'addr_unavail',
  'conn_reset', 'conn_refused', 'eof', 'lgen', 'other',
]);

/** Map a Go/k6 transport error string to an outcome class (same signatures as before). */
export function classifyTransportError(errorString) {
  const e = String(errorString || '').toLowerCase();
  if (e.indexOf('too many open files') >= 0 || e.indexOf('no such host') >= 0) return 'lgen';
  if (e.indexOf('assign requested address') >= 0 || e.indexOf('no buffer space') >= 0) return 'addr_unavail';
  if (e.indexOf('i/o timeout') >= 0 || e.indexOf('operation timed out') >= 0) return 'dial_timeout';
  if (e.indexOf('request timeout') >= 0 || e.indexOf('context deadline') >= 0
      || e.indexOf('client.timeout') >= 0 || e.indexOf('awaiting response headers') >= 0
      || e.indexOf('timeout') >= 0) return 'req_timeout';
  if (e.indexOf('connection reset') >= 0 || e.indexOf('reset by peer') >= 0
      || e.indexOf('broken pipe') >= 0) return 'conn_reset';
  if (e.indexOf('connection refused') >= 0) return 'conn_refused';
  if (e.indexOf('eof') >= 0) return 'eof';
  return 'other';
}

/**
 * Classify one finished request.
 * @param {{cancelled:boolean, status:number, error:string, contentType:string, body:string}} r
 * @param {ReturnType<typeof expectationFor>} exp
 * @returns {{outcome:string, why:string, basis:string|null, events:number, tokens:number,
 *            tools:number, toolIndex:number}}
 */
export function classifyOutcome(r, exp) {
  const none = { why: '', basis: null, events: 0, tokens: 0, tools: 0, toolIndex: -1 };
  if (r.cancelled) return Object.assign({}, none, { outcome: 'cancelled' });
  // k6 reports an error string (e.g. "unexpected EOF") even when headers arrived with status
  // 200, so a mid-stream reset is a transport failure and never reaches the validator.
  if ((r.error && String(r.error).length > 0) || r.status === 0) {
    return Object.assign({}, none, { outcome: classifyTransportError(r.error), why: 'transport' });
  }
  if (r.status >= 500) return Object.assign({}, none, { outcome: 'http_5xx', why: 'status' });
  if (r.status >= 400) return Object.assign({}, none, { outcome: 'http_4xx', why: 'status' });
  const v = validateResponse({ status: r.status, contentType: r.contentType, body: r.body }, exp);
  if (v.outcome === VERDICT.SUCCESS) return Object.assign({}, v, { outcome: 'success' });
  if (v.outcome === VERDICT.INDETERMINATE) return Object.assign({}, v, { outcome: 'indeterminate' });
  return Object.assign({}, v, { outcome: 'incomplete' });
}

/** Completion phase: 'w' warmup scenario; 'm' finished inside main; 'd' finished in drain. */
export function completionPhase(scenario, endMs, mainEndMs) {
  if (scenario !== 'm') return 'w';
  return endMs <= mainEndMs ? 'm' : 'd';
}

/** True when a request counts toward the success-latency population (started in main). */
export function inLatencyPopulation(rec) {
  return rec.sc === 'm' && rec.o === 'success';
}

/**
 * Build the retained raw record. NEVER carries a response payload: only counts and timing.
 * @returns {object} compact JSON-serialisable record (one line in <c>_<i>_outcomes.jsonl)
 */
export function buildRecord(f) {
  return {
    k: 'r',
    sc: f.scenario,
    s: f.startMs,
    e: f.endMs,
    d: f.endMs - f.startMs,
    st: f.status,
    o: f.outcome,
    w: f.why || '',
    bs: f.basis || '',
    ev: f.events,
    tk: f.tokens,
    tl: f.tools,
    ti: f.toolIndex,
    cp: f.completion,
    ttft: f.ttftMs === undefined ? null : f.ttftMs,
    by: f.bytes === undefined ? null : f.bytes,
    ec: f.errorCode || 0,
  };
}

export { expectationFor };
