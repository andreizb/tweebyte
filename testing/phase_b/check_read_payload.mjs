// Run the actual k6 module with an in-memory HTTP recorder and supplied SQL expectations.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import vm from 'node:vm';
import { matchesRead } from './read_response.mjs';

if (process.argv[2] === '--gateway') {
  const { workload, reference, pages } = JSON.parse(readFileSync(0, 'utf8'));
  assert.equal(pages.length, reference.pages.length);
  for (const [page, response] of pages.entries()) {
    assert.ok(matchesRead(workload, response, reference, page), workload + ' page ' + page + ' differs from primary SQL');
  }
  process.exit(0);
}

const [bundle, witness] = process.argv.slice(2);
const trial = JSON.parse(readFileSync(join(bundle, 'trial.json')));
const expected = JSON.parse(readFileSync(witness));
const execution = { scenario: {}, vu: { metrics: { metadata: {} } } };
const tokens = Object.fromEntries(expected.map((key, index) => [key.owner, 'token-' + index]));
const outcomes = [];
let response;
let calls = 0;
const http = {
  expectedStatuses: (...values) => values,
  get(url, options) {
    calls++;
    const ordinal = execution.scenario.iterationInTest;
    const owner = expected[ordinal % expected.length].owner;
    const page = Math.floor(ordinal / expected.length) % trial.pages;
    const path = trial.identity.workload === 'ordered-feed-page' ?
      '/tweet-service/tweets/' + owner + '/feed?page=' + page + '&size=' + trial.page_size : '/user-service/users/' + owner;
    assert.equal(url, trial.gateway + path);
    assert.equal(options.headers.Authorization, 'Bearer ' + tokens[owner]);
    assert.deepEqual(Array.from(options.responseCallback), [200]);
    assert.equal(options.tags.name, trial.identity.workload);
    assert.equal(execution.vu.metrics.metadata.read_attempt, String(ordinal));
    return response;
  },
};

const context = vm.createContext({ __ENV: { TWEEBYTE_OWNER_TOKENS: 'tokens', TWEEBYTE_EXPECTED: 'witness' },
  open(file) {
    if (file === 'tokens') return JSON.stringify(tokens);
    if (file === 'witness') return JSON.stringify(expected);
    return readFileSync(join(bundle, file), 'utf8');
  },
});
function stub(fields) {
  return new vm.SyntheticModule(Object.keys(fields), function () {
    for (const [k, v] of Object.entries(fields)) this.setExport(k, v);
  }, { context });
}
const modules = {
  './read_response.mjs': new vm.SourceTextModule(readFileSync(join(bundle, 'read_response.mjs'), 'utf8'), { context }),
  'k6/http': stub({ default: http }), 'k6/execution': stub({ default: execution }),
  'k6/data': stub({ SharedArray: class { constructor(_name, fn) { return fn(); } } }),
  'k6/metrics': stub({ Counter: class {
    constructor(name) { assert.equal(name, 'read_assessments'); }
    add(value, tags) { assert.equal(value, 1); assert.equal(tags.name, trial.identity.workload); outcomes.push(tags.outcome); }
  } }),
};
const module = new vm.SourceTextModule(readFileSync(join(bundle, 'gateway_read.js'), 'utf8'), { context });
await module.link(name => modules[name]);
await module.evaluate();
const scenario = module.namespace.options.scenarios.reads;
assert.equal(scenario.executor, 'constant-arrival-rate');
assert.equal(scenario.rate, trial.load.rate_per_second);
assert.equal(module.namespace.options.maxRedirects, 0);
for (let ordinal = 0; ordinal < expected.length * trial.pages; ordinal++) {
  execution.scenario.iterationInTest = ordinal;
  const ref = expected[ordinal % expected.length];
  const page = Math.floor(ordinal / expected.length) % trial.pages;
  const good = ref.pages[page].map(post => trial.identity.workload === 'ordered-feed-page' ?
    { ...post, user_id: ref.author } : { ...post });
  const body = posts => trial.identity.workload === 'ordered-feed-page' ? posts :
    { id: ref.owner, user_name: ref.handle, followers: ref.followers, following: ref.following, tweets: posts };
  for (const [status, json, verdict] of [
    [200, () => body(good), 'read'], [200, () => body(good.toReversed()), 'wrong-body'],
    [200, () => body(good.map(p => ({ ...p, user_id: 'another-owner' }))), 'wrong-body'],
    [200, () => body(good.map(p => ({ ...p, retweets_count: p.retweets_count + 1 }))), 'wrong-body'],
    [200, () => { throw new Error('truncated JSON'); }, 'wrong-body'],
    [401, () => assert.fail('unexpected decode'), 'http-error'],
  ]) {
    response = { status, json };
    module.namespace.default();
    assert.equal(outcomes.at(-1), verdict);
  }
}
assert.equal(outcomes.length, calls);
console.log(JSON.stringify({ cases: calls }));
