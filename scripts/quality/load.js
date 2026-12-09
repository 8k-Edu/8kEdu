// Short read-only load smoke for the local widget API (serve.py). Not a capacity test: it
// proves a handful of concurrent readers see stable latency and no errors.
//
//   k6 run scripts/quality/load.js
//   k6 run -e API=http://127.0.0.1:8756 scripts/quality/load.js
import http from 'k6/http'
import { check, sleep } from 'k6'

const API = __ENV.API || 'http://127.0.0.1:8756'

export const options = {
  scenarios: {
    reads: {
      executor: 'ramping-vus',
      startVUs: 1,
      stages: [
        { duration: '10s', target: 20 },
        { duration: '20s', target: 20 },
        { duration: '5s', target: 0 },
      ],
      gracefulRampDown: '3s',
      gracefulStop: '5s',
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<100'],
    'http_req_duration{endpoint:transcript}': ['p(95)<150'],
  },
  summaryTrendStats: ['avg', 'p(95)', 'p(99)', 'max'],
}

const ENDPOINTS = [
  { tag: 'health', url: `${API}/api/health` },
  { tag: 'info', url: `${API}/api/info` },
  { tag: 'transcript', url: `${API}/api/transcript/have?video=kCc8FmEb1nY` },
]

export default function () {
  for (const { tag, url } of ENDPOINTS) {
    const res = http.get(url, { tags: { endpoint: tag }, timeout: '5s' })
    check(res, {
      [`${tag} 200`]: (r) => r.status === 200,
      [`${tag} json`]: (r) => r.headers['Content-Type']?.includes('application/json'),
    })
  }
  sleep(0.2)
}
