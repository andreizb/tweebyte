// Execute the k6 request builder against an in-memory HTTP recorder. No network client is installed.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { join } from 'node:path';

const [folder, ...ordinals] = process.argv.slice(2);
const read = (file) => readFileSync(join(folder, file), 'utf8');
const trial = JSON.parse(read('trial.json'));
const keys = JSON.parse(read('keys.json'));
const tokens = Object.fromEntries(keys.map((key, index) => [key.owner, 'test-owner-' + index]));
const execution = { scenario: {}, vu: { metrics: { metadata: {} } } };
const requests = [];
const http = {
  expectedStatuses: (...codes) => codes,
  put(url, payload, params) {
    const owner = keys[execution.scenario.iterationInTest % keys.length].owner;
    assert.equal(params.headers.Authorization, 'Bearer ' + tokens[owner]);
    assert.equal(params.headers['Content-Type'], 'application/json');
    assert.deepEqual(Array.from(params.responseCallback), [200, 409]);
    assert.equal(params.tags.name, 'conditional-tweet-edit');
    requests.push({ url, ...JSON.parse(payload), attempt: execution.vu.metrics.metadata.edit_attempt });
  },
};
const context = vm.createContext({
  __ENV: { TWEEBYTE_OWNER_TOKENS: 'owner-tokens' },
  open: (file) => file === 'owner-tokens' ? JSON.stringify(tokens) : read(file),
});
function stub(fields) {
  return new vm.SyntheticModule(Object.keys(fields), function () {
    for (const [name, value] of Object.entries(fields)) this.setExport(name, value);
  }, { context });
}
const modules = {
  'k6/http': stub({ default: http }), 'k6/execution': stub({ default: execution }),
  'k6/data': stub({ SharedArray: class { constructor(_name, setup) { return setup(); } } }),
};
const source = new vm.SourceTextModule(read('conditional_edit.js'), { context });
await source.link((name) => modules[name]);
await source.evaluate();
for (const value of ordinals) {
  execution.scenario.iterationInTest = Number(value);
  source.namespace.default();
}
assert.equal(requests.length, ordinals.length);
assert.equal(source.namespace.options.scenarios.edits.rate, trial.load.rate_per_second);
process.stdout.write(JSON.stringify(requests));
