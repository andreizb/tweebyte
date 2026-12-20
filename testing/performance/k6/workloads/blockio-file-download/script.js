// Blocking file-download benchmark.
// GET /media/{id} streams a resident 256 KiB blob in 64 KiB chunks at a throttled
// 6.25 MB/s, measuring the blocking-I/O memory/throughput shape. run.sh seeds the
// blob + passes --api-path /media/{id}; the default below is the same deterministic
// id (uuid5 "tweebyte-benchmark-media:file-download") so a standalone k6 run hits
// the seeded asset too.

import http from 'k6/http';
import { Trend, Counter } from 'k6/metrics';
import exec from 'k6/execution';
import { sleep } from 'k6';

const gatewayHeaders = __ENV.TWEEBYTE_GATEWAY_TOKEN ? { Authorization: 'Bearer ' + __ENV.TWEEBYTE_GATEWAY_TOKEN } : {};
const BASE_URL = __ENV.BASE_URL || 'http://localhost:9091';
const API_PATH = __ENV.API_PATH || '/media/d6ba0eab-a599-5d12-ba74-4be057e9c2ee';
const CONCURRENCY = Number(__ENV.CONCURRENCY || 8);
const WARMUP_SECS = __ENV.WARMUP_SECS || '60s';
const DURATION = __ENV.DURATION || '3m';

const mainLatency = new Trend('main_http_req_duration', true);
const mainHttpReqs = new Counter('main_http_reqs');
const mainHttpErrors = new Counter('main_http_errors');

export const options = {
  discardResponseBodies: false,
  systemTags: ['status', 'method', 'name', 'group', 'scenario', 'check', 'error'],
  scenarios: {
    warmup: {
      executor: 'constant-vus',
      vus: CONCURRENCY,
      duration: WARMUP_SECS,
      exec: 'getMedia',
      tags: { phase: 'warmup' },
      gracefulStop: '0s',
    },
    main: {
      executor: 'constant-vus',
      vus: CONCURRENCY,
      duration: DURATION,
      startTime: WARMUP_SECS,
      exec: 'getMedia',
      tags: { phase: 'main' },
      gracefulStop: '0s',
    },
  },
  summaryTrendStats: ['count', 'min', 'avg', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
};

export function getMedia() {
  const isMain = exec.scenario.name === 'main';
  const url = `${BASE_URL}${API_PATH}`;
  const res = http.get(url, {
    headers: { ...gatewayHeaders, Connection: 'keep-alive' },
    tags: { name: API_PATH },
  });

  if (isMain) {
    mainLatency.add(res.timings.duration);
    mainHttpReqs.add(1);
    if (res.status >= 400 || res.error) {
      mainHttpErrors.add(1);
    }
  }

  if (res.timings.duration < 5) sleep(0.005);
}
