import http from 'k6/http';
import { check, sleep } from 'k6';

// ----------------------------------------------------------------------------
// LOAD TEST: Unified Control Plane
// Validates that the abstraction simplification did not degrade performance.
// Goal: 5000 RPS with p99 latency < 15ms
// ----------------------------------------------------------------------------

export const options = {
  stages: [
    { duration: '30s', target: 1000 }, // Ramp up
    { duration: '1m', target: 5000 },  // Peak load
    { duration: '30s', target: 0 },    // Ramp down
  ],
  thresholds: {
    // 99% of requests must complete below 15ms
    http_req_duration: ['p(99)<15'], 
    // Error rate must be completely zero during steady state
    http_req_failed: ['rate<0.0001'],
  },
};

export default function () {
  const url = 'http://localhost:8000/api/v1/route';
  
  const payload = JSON.stringify({
    tenant_id: 'tenant_loadtest_99',
    org_id: 'org_enterprise',
    prompt: 'Load test request for control plane',
  });

  const params = {
    headers: {
      'Content-Type': 'application/json',
      'Authorization': 'Bearer test-token-123'
    },
  };

  const res = http.post(url, payload, params);

  check(res, {
    'status is 200': (r) => r.status === 200,
    'returns valid target region': (r) => r.json().hasOwnProperty('target_region'),
  });

  // Brief sleep to pace the iterations
  sleep(0.01);
}
