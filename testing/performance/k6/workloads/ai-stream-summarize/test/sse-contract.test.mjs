// Node tests for the shared SSE-contract validator + outcome classifier.
//   node --test testing/performance/k6/workloads/ai-stream-summarize/test/
// The same vectors run under real k6 via test/validator-selftest.k6.js.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

import { parseSse, expectationFor } from '../lib/sse-contract.js';
import {
  classifyOutcome, classifyTransportError, completionPhase, buildRecord, inLatencyPopulation,
  OUTCOMES, FAILURE_OUTCOMES,
} from '../lib/outcome.js';

const here = dirname(fileURLToPath(import.meta.url));
const vectors = JSON.parse(readFileSync(join(here, 'fixtures', 'sse-vectors.json'), 'utf8'));

for (const v of vectors) {
  test(`vector: ${v.name}`, () => {
    const r = classifyOutcome(
      { cancelled: false, status: v.status, error: v.error, contentType: v.contentType, body: v.body },
      expectationFor(v.cfg));
    for (const [k, want] of Object.entries(v.expect)) {
      assert.equal(r[k], want, `${v.name}: field ${k} = ${JSON.stringify(r[k])}, want ${JSON.stringify(want)} (full: ${JSON.stringify(r)})`);
    }
  });
}

test('only a validated complete W2 stream is a success', () => {
  const successes = vectors.filter((v) => v.expect.outcome === 'success').map((v) => v.name);
  for (const v of vectors) {
    const r = classifyOutcome(
      { cancelled: false, status: v.status, error: v.error, contentType: v.contentType, body: v.body },
      expectationFor(v.cfg));
    assert.equal(r.outcome === 'success', successes.includes(v.name), v.name);
  }
});

test('HTTP 200 truncated after the tool event is not a success (handoff write rejected after 200)', () => {
  const v = vectors.find((x) => x.name === 'w2-truncated-clean-200');
  const r = classifyOutcome({ cancelled: false, status: 200, error: '', contentType: v.contentType, body: v.body }, expectationFor(v.cfg));
  assert.equal(r.outcome, 'incomplete');
  assert.equal(r.why, 'short_stream');
  assert.equal(r.tools, 1);
  assert.ok(r.tokens < 150);
});

test('record carries counts and timing, never a response payload', () => {
  const rec = buildRecord({
    scenario: 'm', startMs: 1000, endMs: 3000, status: 200, outcome: 'success', why: '',
    basis: 'event-count', events: 151, tokens: 150, tools: 1, toolIndex: 75, completion: 'm',
    ttftMs: 140, bytes: 2018, errorCode: 0,
  });
  assert.deepEqual(Object.keys(rec).sort(), ['bs', 'by', 'cp', 'd', 'e', 'ec', 'ev', 'k', 'o', 's', 'sc', 'st', 'tk', 'tl', 'ti', 'ttft', 'w'].sort());
  assert.equal(rec.d, 2000);
  assert.ok(!JSON.stringify(rec).includes('tok'));
});

test('completion phase: started in main, finished after main end is drain', () => {
  assert.equal(completionPhase('m', 1000, 5000), 'm');
  assert.equal(completionPhase('m', 5000, 5000), 'm');
  assert.equal(completionPhase('m', 5001, 5000), 'd');
  assert.equal(completionPhase('w', 9999, 5000), 'w');
});

test('latency population is validated successes started in main only', () => {
  assert.equal(inLatencyPopulation({ sc: 'm', o: 'success' }), true);
  assert.equal(inLatencyPopulation({ sc: 'w', o: 'success' }), false);
  assert.equal(inLatencyPopulation({ sc: 'm', o: 'incomplete' }), false);
  assert.equal(inLatencyPopulation({ sc: 'm', o: 'indeterminate' }), false);
});

test('outcome vocabulary: failures exclude success, indeterminate and cancelled', () => {
  for (const f of FAILURE_OUTCOMES) assert.ok(OUTCOMES.includes(f));
  for (const n of ['success', 'indeterminate', 'cancelled']) assert.ok(!FAILURE_OUTCOMES.includes(n));
});

test('transport error signatures', () => {
  assert.equal(classifyTransportError('unexpected EOF'), 'eof');
  assert.equal(classifyTransportError('dial: i/o timeout'), 'dial_timeout');
  assert.equal(classifyTransportError('dial: connection refused'), 'conn_refused');
  assert.equal(classifyTransportError('read: connection reset by peer'), 'conn_reset');
  assert.equal(classifyTransportError('request timeout'), 'req_timeout');
  assert.equal(classifyTransportError('dial: too many open files'), 'lgen');
  assert.equal(classifyTransportError('something odd'), 'other');
});

test('parseSse: blank-line terminator is required', () => {
  assert.equal(parseSse('data:a\n\ndata:b\n\n').events.length, 2);
  const p = parseSse('data:a\n\ndata:b');
  assert.equal(p.events.length, 1);
  assert.equal(p.partial, true);
  assert.equal(parseSse('data:a\ndata:b\n\n').events[0].data, 'a\nb');
  assert.equal(parseSse('data:tok0 \n\n').events[0].data, 'tok0 ');
});

test('cancelled requests are never validated', () => {
  const r = classifyOutcome({ cancelled: true, status: 0, error: 'timeout', contentType: '', body: '' }, expectationFor({ workload: 'W1', transport: 'sse', backend: 'mock', tokensPerResponse: 150 }));
  assert.equal(r.outcome, 'cancelled');
});

test('live handoff never counts HTTP-clean SSE as confirmed completion', () => {
  const exp = expectationFor({workload:'W1', transport:'sse', backend:'live', dispatchMode:'handoff'});
  for (const body of ['data:a\n\n', 'data:a\n\ndata:b\n\n']) {
    const verdict = classifyOutcome({status:200, contentType:'text/event-stream', body}, exp);
    assert.equal(verdict.outcome, 'indeterminate');
    assert.equal(verdict.why, 'provider_completion_not_observable');
    assert.equal(verdict.basis, null);
  }
  assert.equal(classifyOutcome({status:200, contentType:'text/event-stream', body:'data:a\n'}, exp).outcome, 'incomplete');
  assert.equal(classifyOutcome({status:200, error:'unexpected EOF'}, exp).outcome, 'eof');
  assert.equal(classifyOutcome({status:503}, exp).outcome, 'http_5xx');
});
