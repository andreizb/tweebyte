import http from 'k6/http';
import exec from 'k6/execution';
import { SharedArray } from 'k6/data';

const trial = JSON.parse(open('./trial.json'));
const keys = new SharedArray('seeded-edit-keys', () => JSON.parse(open('./keys.json')));
const tokens = new SharedArray('owner-tokens', () => {
  const credentials = JSON.parse(open(__ENV.TWEEBYTE_OWNER_TOKENS));
  return keys.map((key) => {
    const token = credentials[key.owner];
    if (typeof token !== 'string' || !token.trim()) {
      throw new Error('Missing token for a selected fixture owner');
    }
    return token;
  });
});
const load = trial.load;

export const options = {
  discardResponseBodies: true,
  maxRedirects: 0,
  systemTags: ['name', 'method', 'status', 'scenario', 'expected_response', 'error_code'],
  tags: { physical_trial_id: trial.physical_trial_id },
  scenarios: {
    edits: {
      executor: 'constant-arrival-rate', rate: load.rate_per_second, timeUnit: '1s',
      duration: load.seconds + 's', gracefulStop: load.drain_seconds + 's',
      preAllocatedVUs: load.preallocated_vus, maxVUs: load.max_vus,
    },
  },
};

const expected = http.expectedStatuses(200, 409);

export default function () {
  const attempt = exec.scenario.iterationInTest;
  const keyIndex = attempt % keys.length;
  const wave = Math.floor(attempt / keys.length);
  const revision = Math.floor(wave / load.contenders);
  const contender = wave % load.contenders;
  const key = keys[keyIndex];
  const content = key.edits[revision % key.edits.length] + ' #choice' + contender + ' edit ' + attempt;
  exec.vu.metrics.metadata.edit_attempt = String(attempt);
  http.put(trial.gateway + '/tweet-service/tweets/' + key.owner + '/' + key.tweet,
    JSON.stringify({ content, revision }), {
      headers: { Authorization: 'Bearer ' + tokens[keyIndex], 'Content-Type': 'application/json' },
      tags: { name: 'conditional-tweet-edit' },
      timeout: load.timeout_seconds + 's',
      responseCallback: expected,
    });
}
