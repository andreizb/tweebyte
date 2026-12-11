import http from 'k6/http';
import exec from 'k6/execution';
import { SharedArray } from 'k6/data';
import { Counter } from 'k6/metrics';
import { matchesRead } from './read_response.mjs';

const trial = JSON.parse(open('./trial.json'));
const workload = trial.identity.workload;
const load = trial.load;
const expected = new SharedArray('independent SQL expectations', () => JSON.parse(open(__ENV.TWEEBYTE_EXPECTED)));
const tokens = new SharedArray('owner tokens', () => {
  const values = JSON.parse(open(__ENV.TWEEBYTE_OWNER_TOKENS));
  return expected.map(({ owner }) => {
    if (typeof values[owner] !== 'string' || !values[owner].trim()) throw new Error('Missing fixture owner token');
    return values[owner];
  });
});
const assessments = new Counter('read_assessments');

export const options = {
  maxRedirects: 0,
  systemTags: ['name', 'method', 'status', 'scenario', 'expected_response', 'error_code'],
  tags: { physical_trial_id: trial.identity.physical_trial_id },
  scenarios: {
    reads: { executor: 'constant-arrival-rate', rate: load.rate_per_second, timeUnit: '1s',
      duration: load.seconds + 's', gracefulStop: load.drain_seconds + 's',
      preAllocatedVUs: load.preallocated_vus, maxVUs: load.max_vus },
  },
};

export default function () {
  const ordinal = exec.scenario.iterationInTest;
  // k6 can start another iteration at the end of the arrival window.
  if (ordinal >= trial.offered) return;
  const index = ordinal % expected.length;
  const reference = expected[index];
  const page = Math.floor(ordinal / expected.length) % reference.pages.length;
  const path = workload === 'authenticated-profile-read' ? '/user-service/users/' + reference.owner :
    '/tweet-service/tweets/' + reference.owner + '/feed?page=' + page + '&size=' + trial.page_size;
  const requestId = trial.identity.physical_trial_id + '/' + ordinal;
  exec.vu.metrics.metadata.read_attempt = String(ordinal);
  exec.vu.metrics.metadata.request_id = requestId;
  const response = http.get(trial.gateway + path, {
    headers: { Authorization: 'Bearer ' + tokens[index], 'X-Request-ID': requestId }, tags: { name: workload },
    timeout: load.timeout_seconds + 's', responseCallback: http.expectedStatuses(200),
  });
  let outcome = 'http-error';
  if (response.status === 200) {
    outcome = 'wrong-body';
    try {
      if (matchesRead(workload, response.json(), reference, page)) outcome = 'read';
    } catch (error) {
      // A malformed successful response has its own outcome in the same attempt ledger.
    }
  }
  assessments.add(1, { name: workload, outcome });
}
