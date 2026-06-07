import http from 'k6/http';
import ws from 'k6/ws';
import { check, sleep } from 'k6';
import { Counter, Rate, Trend } from 'k6/metrics';
import { randomString, randomIntBetween } from 'https://jslib.k6.io/k6-utils/1.2.0/index.js';

// Configuration for hyperscale simulation
export const options = {
  scenarios: {
    // 1. Simulate huge bursts of prompt analysis requests
    prompt_bursts: {
      executor: 'ramping-arrival-rate',
      startRate: 1000,
      timeUnit: '1s',
      preAllocatedVUs: 5000,
      maxVUs: 20000,
      stages: [
        { target: 10000, duration: '1m' }, // Ramp up to 10k ops/sec
        { target: 10000, duration: '3m' }, // Sustain
        { target: 0, duration: '1m' },     // Ramp down
      ],
    },
    // 2. Simulate distributed tenant workflows crossing boundaries
    tenant_workflows: {
      executor: 'constant-vus',
      vus: 500,
      duration: '5m',
    }
  },
  thresholds: {
    http_req_duration: ['p(99)<200', 'p(99.9)<500'], // P99 < 200ms, P999 < 500ms
    http_req_failed: ['rate<0.001'],                 // < 0.1% error rate
  }
};

// Custom metrics
const analyzeLatency = new Trend('analyze_latency');
const workflowErrors = new Rate('workflow_error_rate');

export default function () {
  const BASE_URL = __ENV.API_URL || 'http://127.0.0.1:8000';
  const tenantId = `org_${randomString(8)}`;
  
  // 1. Send Prompt Analysis
  const payload = JSON.stringify({
    raw_prompt: `Analyze this hyperscale data: ${randomString(100)}`,
    target_mode: 'fast',
    organization_id: tenantId
  });

  const headers = {
    'Content-Type': 'application/json',
    'X-Tenant-ID': tenantId,
    'X-User-ID': `user_${randomIntBetween(1, 10000)}`
  };

  const res = http.post(`${BASE_URL}/api/analyze-prompt`, payload, { headers });
  
  check(res, {
    'status is 200': (r) => r.status === 200,
    'has valid trace': (r) => r.headers['X-Trace-ID'] !== undefined,
  });

  analyzeLatency.add(res.timings.duration);
  if (res.status !== 200) workflowErrors.add(1);

  // Random pacing to simulate natural jitter
  sleep(randomIntBetween(1, 5) / 10.0);
}
