// Shared SSE-contract validator for the AI streaming benchmark.
//
// ONE implementation, imported by the real k6 script (script.js, via lib/outcome.js) and by
// the Node / k6 self-tests. Pure ES module: no k6 imports, no I/O, so it loads unchanged
// under Node (`node --test`) and under k6.
//
// Why this exists: HTTP 200 is not success. The async stack commits the 200 before the
// worker emits any event, and the handoff dispatch mode can reject a write AFTER the 200 is
// on the wire. The client then sees a clean HTTP-level end of a SHORT stream. The only
// defence is validating the stream itself.
//
// Wire contract (verified against both tweet-service AiController implementations):
//   * every event is a bare `data:<token>` event; no `event:` name, no terminal sentinel;
//   * W0 mock-stream  : exactly `mockTokens` token events;
//   * W1 summarize    : exactly `tokensPerResponse` token events (mock backend);
//   * W2 with tool    : `toolAfter` token events, then ONE `[tool:<userName>]` event, then
//                       the remaining tokens (total tokens + 1). The tool event is emitted
//                       only when a token follows the trigger position, i.e. when
//                       tokensPerResponse > toolAfter;
//   * buffered W1     : JSON `{"response": "<word> <word> ... "}` with one word per token.
//
// Live backend: the model owns the token count, so the count cannot be asserted. The
// verdict is then 'success' with basis 'clean-termination' (framing valid, >=1 token event,
// stream ended cleanly, W2 tool order valid), or 'indeterminate' when completeness cannot
// be determined (W2 stream too short to exercise the tool call).

export const TOOL_RE = /^\[tool:([^\]]*)\]$/;

export const VERDICT = Object.freeze({
  SUCCESS: 'success',
  INDETERMINATE: 'indeterminate',
  INCOMPLETE: 'incomplete',
});

export const BASIS = Object.freeze({
  EVENT_COUNT: 'event-count',
  CLEAN_TERMINATION: 'clean-termination',
  JSON_BODY: 'json-body',
});

/**
 * Parse an SSE body. Only events terminated by a blank line are returned in `events`;
 * anything after the last blank line sets `partial`.
 * @param {string} body
 * @returns {{events: {data: string, type: string|null}[], partial: boolean, badFields: string[]}}
 */
export function parseSse(body) {
  const text = (body || '').replace(/\r\n?/g, '\n');
  const events = [];
  const badFields = [];
  let dataLines = [];
  let type = null;
  let pending = false; // an event has started but its blank-line terminator was not seen
  let pos = 0;
  while (pos < text.length) {
    const nl = text.indexOf('\n', pos);
    if (nl < 0) {
      // trailing fragment without newline: a partial line
      return { events, partial: true, badFields };
    }
    const line = text.slice(pos, nl);
    pos = nl + 1;
    if (line === '') {
      if (dataLines.length > 0) {
        events.push({ data: dataLines.join('\n'), type });
      } else if (type !== null) {
        badFields.push('event_without_data');
      }
      dataLines = [];
      type = null;
      pending = false;
      continue;
    }
    if (line.charAt(0) === ':') {
      continue; // comment / keep-alive
    }
    const colon = line.indexOf(':');
    const name = colon < 0 ? line : line.slice(0, colon);
    let value = colon < 0 ? '' : line.slice(colon + 1);
    if (value.charAt(0) === ' ') {
      value = value.slice(1);
    }
    pending = true;
    if (name === 'data') {
      dataLines.push(value);
    } else if (name === 'event') {
      type = value;
    } else if (name !== 'id' && name !== 'retry') {
      badFields.push('unknown_field');
    }
  }
  return { events, partial: pending, badFields };
}

/**
 * Build the expectation for a cell. `exact` is true only for the deterministic mock backend.
 * @param {{workload:string, transport:string, backend:string, tokensPerResponse:number,
 *          mockTokens:number, toolAfter:number, toolUser?:string}} cfg
 */
export function expectationFor(cfg) {
  const workload = String(cfg.workload || '').toUpperCase();
  const transport = String(cfg.transport || 'sse').toLowerCase();
  const backend = String(cfg.backend || 'mock').toLowerCase();
  const exact = backend === 'mock';
  const toolAfter = Number.isFinite(cfg.toolAfter) ? cfg.toolAfter : 75;
  let tokens = null;
  if (exact) {
    tokens = workload === 'W0' ? Number(cfg.mockTokens) : Number(cfg.tokensPerResponse);
  }
  const tool = workload === 'W2' && transport === 'sse';
  const expectTool = tool && exact ? tokens > toolAfter : null; // null = unknown (live)
  return {
    workload, transport, backend, exact, tokens, tool, toolAfter, expectTool,
    toolUser: cfg.toolUser || '',
    requireUnobservableCompletion: backend === 'live' && cfg.dispatchMode === 'handoff',
  };
}

function fail(why, extra) {
  return Object.assign({ outcome: VERDICT.INCOMPLETE, why, basis: null }, extra);
}

/**
 * Validate a 2xx streaming/buffered response body against the contract.
 * @param {{status:number, contentType:string, body:string}} resp
 * @param {ReturnType<typeof expectationFor>} exp
 * @returns {{outcome:string, why:string, basis:string|null, events:number, tokens:number,
 *            tools:number, toolIndex:number}}
 */
export function validateResponse(resp, exp) {
  const base = { events: 0, tokens: 0, tools: 0, toolIndex: -1 };
  if (resp.status !== 200) {
    return fail('status', base);
  }
  if (exp.transport === 'buffered') {
    return validateBuffered(resp, exp, base);
  }
  const ct = String(resp.contentType || '').toLowerCase();
  if (ct.indexOf('text/event-stream') !== 0) {
    return fail('content_type', base);
  }
  const parsed = parseSse(resp.body);
  const evs = parsed.events;
  const counts = { events: evs.length, tokens: 0, tools: 0, toolIndex: -1 };
  for (let i = 0; i < evs.length; i++) {
    const e = evs[i];
    if (TOOL_RE.test(e.data)) {
      counts.tools++;
      if (counts.toolIndex < 0) counts.toolIndex = i;
    } else {
      counts.tokens++;
    }
  }
  if (parsed.partial) return fail('partial_event', counts);
  if (evs.length === 0) return fail('empty', counts);
  for (const e of evs) {
    if (e.type !== null && e.type !== 'message') return fail('unexpected_event_type', counts);
  }
  if (parsed.badFields.length > 0) return fail('malformed_framing', counts);
  for (const e of evs) {
    if (e.data === '') return fail('empty_event', counts);
  }

  // tool-event rules
  if (!exp.tool && counts.tools > 0) return fail('unexpected_tool_event', counts);
  if (exp.tool) {
    if (counts.tools > 1) return fail('tool_duplicate', counts);
    if (exp.expectTool === true && counts.tools === 0) return fail('tool_missing', counts);
    if (exp.expectTool === false && counts.tools === 1) return fail('unexpected_tool_event', counts);
    if (counts.tools === 1) {
      if (counts.toolIndex !== exp.toolAfter) return fail('tool_order', counts);
      if (counts.toolIndex === evs.length - 1) return fail('tool_order', counts); // nothing after it
      if (exp.toolUser) {
        const m = TOOL_RE.exec(evs[counts.toolIndex].data);
        if (!m || m[1] !== exp.toolUser) return fail('tool_payload', counts);
      }
    }
  }

  if (exp.exact) {
    if (counts.tokens < exp.tokens) return fail('short_stream', counts);
    if (counts.tokens > exp.tokens) return fail('long_stream', counts);
    return Object.assign({ outcome: VERDICT.SUCCESS, why: '', basis: BASIS.EVENT_COUNT }, counts);
  }

  // live backend: count is not assertable
  if (counts.tokens < 1) return fail('no_tokens', counts);
  if (exp.tool && counts.tools === 0) {
    return Object.assign({ outcome: VERDICT.INDETERMINATE, why: 'tool_not_exercised', basis: null }, counts);
  }
  if (exp.requireUnobservableCompletion) {
    return Object.assign({ outcome: VERDICT.INDETERMINATE, why: 'provider_completion_not_observable', basis: null }, counts);
  }
  return Object.assign({ outcome: VERDICT.SUCCESS, why: '', basis: BASIS.CLEAN_TERMINATION }, counts);
}

function validateBuffered(resp, exp, base) {
  const ct = String(resp.contentType || '').toLowerCase();
  if (ct.indexOf('application/json') !== 0) return fail('content_type', base);
  let obj;
  try {
    obj = JSON.parse(resp.body);
  } catch (e) {
    return fail('bad_json', base);
  }
  const text = obj && typeof obj.response === 'string' ? obj.response : null;
  if (text === null) return fail('bad_json', base);
  const words = text.split(' ').filter((w) => w.length > 0).length;
  const counts = { events: words, tokens: words, tools: 0, toolIndex: -1 };
  if (words === 0) return fail('empty_response', counts);
  if (exp.exact) {
    if (words < exp.tokens) return fail('short_response', counts);
    if (words > exp.tokens) return fail('long_response', counts);
    return Object.assign({ outcome: VERDICT.SUCCESS, why: '', basis: BASIS.JSON_BODY }, counts);
  }
  return Object.assign({ outcome: VERDICT.SUCCESS, why: '', basis: BASIS.JSON_BODY }, counts);
}
