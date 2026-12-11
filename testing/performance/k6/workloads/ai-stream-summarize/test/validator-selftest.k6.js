// Real-k6 self-test of the shared validator (no server, no load): runs every vector through
// the SAME lib/outcome.js + lib/sse-contract.js modules that script.js imports.
//   k6 run testing/performance/k6/workloads/ai-stream-summarize/test/validator-selftest.k6.js
import { expectationFor } from '../lib/sse-contract.js';
import { classifyOutcome } from '../lib/outcome.js';

const vectors = JSON.parse(open('./fixtures/sse-vectors.json'));

export const options = { vus: 1, iterations: 1 };

export default function () {
  let bad = 0;
  for (const v of vectors) {
    const r = classifyOutcome(
      { cancelled: false, status: v.status, error: v.error, contentType: v.contentType, body: v.body },
      expectationFor(v.cfg));
    for (const key of Object.keys(v.expect)) {
      if (r[key] !== v.expect[key]) {
        bad++;
        console.error(`FAIL ${v.name}: ${key}=${JSON.stringify(r[key])} want ${JSON.stringify(v.expect[key])}`);
      }
    }
  }
  if (bad > 0) {
    throw new Error(`${bad} validator vector mismatches under k6`);
  }
  console.log(`validator-selftest: ${vectors.length} vectors OK under k6`);
}
