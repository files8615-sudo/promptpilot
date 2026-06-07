/**
 * validation/load/k6_load_test.js
 * ─────────────────────────────────
 * k6 hyperscale load test for the AI Runtime Governance Platform.
 *
 * Ramp profile: 100 → 10,000 VUs over 10 minutes, then sustain for 5 min.
 * Tests: API latency, WebSocket throughput, policy evaluation rate,
 *        workflow submission, queue behavior under saturation.
 *
 * Run: k6 run --env BASE_URL=http://localhost:8000 validation/load/k6_load_test.js
 *      k6 run --vus 1000 --duration 60s validation/load/k6_load_test.js  (smoke test)
 */
import http from 'k6/http';
import ws from 'k6/ws';
import { check, sleep, group } from 'k6';
import { Counter, Rate, Trend, Gauge } from 'k6/metrics';
import { randomString, randomItem } from 'https://jslib.k6.io/k6-utils/1.2.0/index.js';

// ─── Custom Metrics ────────────────────────────────────────────────────────
const apiLatency      = new Trend('ai_runtime_api_latency_ms', true);
const policyEvalRate  = new Rate('ai_runtime_policy_eval_success');
const workflowSubmits = new Counter('ai_runtime_workflow_submits');
const wsMessages      = new Counter('ai_runtime_ws_messages_received');
const tokenBudgetHits = new Counter('ai_runtime_token_budget_exhaustions');
const queueDepth      = new Gauge('ai_runtime_queue_depth');

// ─── Configuration ─────────────────────────────────────────────────────────
const BASE_URL  = __ENV.BASE_URL  || 'http://localhost:8000';
const WS_URL    = __ENV.WS_URL    || 'ws://localhost:8000';
const AUTH_TOKEN = __ENV.AUTH_TOKEN || 'dev-test-token';

const TENANT_IDS = ['tenant-alpha', 'tenant-beta', 'tenant-gamma', 'tenant-delta'];
const PROVIDERS  = ['openai/gpt-4', 'anthropic/claude-3.7', 'google/gemini-pro'];
const QOS_TIERS  = ['critical', 'standard', 'batch'];

// ─── Load Profile ──────────────────────────────────────────────────────────
export const options = {
  scenarios: {
    ramp_load: {
      executor: 'ramping-vus',
      startVUs: 100,
      stages: [
        { duration: '2m',  target: 500  },   // Warm-up
        { duration: '3m',  target: 2000 },   // Ramp to 2k
        { duration: '3m',  target: 5000 },   // Ramp to 5k
        { duration: '2m',  target: 10000 },  // Peak: 10k VUs
        { duration: '5m',  target: 10000 },  // Sustain peak
        { duration: '2m',  target: 100 },    // Cooldown
      ],
      gracefulRampDown: '30s',
    },
    websocket_storm: {
      executor: 'constant-vus',
      vus: 200,
      duration: '17m',
      startTime: '0s',
    },
    policy_hammer: {
      executor: 'constant-arrival-rate',
      rate: 1000,            // 1000 policy evaluations/second
      timeUnit: '1s',
      duration: '17m',
      preAllocatedVUs: 100,
      maxVUs: 500,
    },
  },
  thresholds: {
    // API SLOs
    'http_req_duration{scenario:ramp_load}': ['p(99)<2000', 'p(95)<1000'],
    'http_req_failed{scenario:ramp_load}':   ['rate<0.01'],   // <1% error rate

    // Policy evaluation SLO
    'ai_runtime_policy_eval_success': ['rate>0.995'],          // >99.5% success

    // Custom latency SLO
    'ai_runtime_api_latency_ms': ['p(99)<2000', 'p(999)<5000'],

    // Availability
    'http_req_duration': ['p(50)<500'],                        // Median <500ms
  },
};

// ─── Auth Header ───────────────────────────────────────────────────────────
function authHeaders(tenantId) {
  return {
    'Authorization': `Bearer ${AUTH_TOKEN}`,
    'X-Tenant-ID': tenantId,
    'Content-Type': 'application/json',
  };
}

// ─── Scenario: Ramp Load (API) ─────────────────────────────────────────────
export default function () {
  const tenant = randomItem(TENANT_IDS);
  const headers = authHeaders(tenant);

  group('workflow_submission', () => {
    const payload = JSON.stringify({
      workflow_id: `wf-${randomString(12)}`,
      dag_definition: {
        nodes: ['node-1', 'node-2', 'node-3'],
        edges: [['node-1', 'node-2'], ['node-1', 'node-3']],
      },
      context: { model: randomItem(PROVIDERS), prompt: `Test prompt ${randomString(8)}` },
      tenant_id: tenant,
      qos_tier: randomItem(QOS_TIERS),
      token_budget: 100000,
    });

    const start = Date.now();
    const res = http.post(`${BASE_URL}/api/autonomous/workflows/submit`, payload, { headers });
    const latencyMs = Date.now() - start;

    apiLatency.add(latencyMs);
    workflowSubmits.add(1);

    const ok = check(res, {
      'workflow submit 2xx': (r) => r.status >= 200 && r.status < 300,
      'workflow submit <2s': () => latencyMs < 2000,
    });

    if (res.status === 429) {
      // Queue saturation — expected under peak load
      tokenBudgetHits.add(1);
    }
  });

  group('health_check', () => {
    const res = http.get(`${BASE_URL}/health`, { headers });
    check(res, { 'health 200': (r) => r.status === 200 });
  });

  group('telemetry_snapshot', () => {
    const res = http.get(`${BASE_URL}/api/telemetry/snapshot`, { headers });
    check(res, { 'telemetry 2xx': (r) => r.status < 300 });
    if (res.status === 200) {
      try {
        const body = JSON.parse(res.body);
        queueDepth.add(body.queue_depth || 0);
      } catch (_) {}
    }
  });

  sleep(Math.random() * 0.5); // 0–500ms think time
}

// ─── Scenario: WebSocket Storm ─────────────────────────────────────────────
export function websocket_storm() {
  const tenant = randomItem(TENANT_IDS);
  const url = `${WS_URL}/ws/telemetry?tenant_id=${tenant}&token=${AUTH_TOKEN}`;

  const res = ws.connect(url, {}, (socket) => {
    socket.on('open', () => {
      socket.setInterval(() => {
        socket.send(JSON.stringify({ type: 'ping', ts: Date.now() }));
      }, 1000);
    });

    socket.on('message', (data) => {
      wsMessages.add(1);
      try {
        const msg = JSON.parse(data);
        check(msg, {
          'ws message has type': (m) => Boolean(m.type),
        });
      } catch (_) {}
    });

    socket.on('error', (e) => {
      check(null, { 'ws no error': () => false });
    });

    socket.setTimeout(() => {
      socket.close();
    }, 55000); // Close before iteration timeout
  });

  check(res, { 'ws connected': (r) => r && r.status === 101 });
}

// ─── Scenario: Policy Hammer ───────────────────────────────────────────────
export function policy_hammer() {
  const tenant = randomItem(TENANT_IDS);
  const headers = authHeaders(tenant);

  const payload = JSON.stringify({
    policy_source: `ALLOW api.call IF tenant_id == "${tenant}" AND token_count < 10000`,
    context: {
      tenant_id: tenant,
      token_count: Math.floor(Math.random() * 15000),
      action: 'api.call',
    },
  });

  const res = http.post(`${BASE_URL}/api/governance/evaluate`, payload, { headers });
  policyEvalRate.add(res.status < 300);
  apiLatency.add(res.timings.duration);

  check(res, {
    'policy eval 2xx':  (r) => r.status < 300,
    'policy eval <5ms': (r) => r.timings.duration < 5,
  });
}

// ─── Setup & Teardown ──────────────────────────────────────────────────────
export function setup() {
  console.log(`k6 AI Runtime Load Test starting against ${BASE_URL}`);
  const healthCheck = http.get(`${BASE_URL}/health`);
  if (healthCheck.status !== 200) {
    throw new Error(`Health check failed: ${healthCheck.status}. Abort.`);
  }
  return { started_at: Date.now() };
}

export function teardown(data) {
  const duration_min = (Date.now() - data.started_at) / 60000;
  console.log(`Load test completed after ${duration_min.toFixed(1)} minutes`);
}
