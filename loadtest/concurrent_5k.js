/**
 * k6 Load Test — 1k to 5k Concurrent Users
 * 
 * Run locally:
 *   k6 run loadtest/concurrent_5k.js --env BASE_URL=http://localhost:8000
 * 
 * Run against production:
 *   k6 run loadtest/concurrent_5k.js \
 *     --env BASE_URL=https://api.yourapp.com \
 *     --env TOKEN=<valid_jwt>
 * 
 * SLO Thresholds (fail the test if violated):
 *   - p(95) of all requests < 900ms
 *   - Error rate < 1%
 *   - FAST mode p99 < 1500ms
 */
import http from 'k6/http';
import ws from 'k6/ws';
import { check, sleep } from 'k6';
import { Counter, Histogram, Rate } from 'k6/metrics';

// ── Custom Metrics ────────────────────────────────────────────
const fastModeErrors = new Rate('fast_mode_errors');
const proModeErrors  = new Rate('pro_mode_errors');
const admissionRejections = new Counter('admission_rejections_503');
const wsConnectFailures   = new Counter('ws_connect_failures');

// ── Config ────────────────────────────────────────────────────
const BASE_URL    = __ENV.BASE_URL || 'http://localhost:8000';
const TOKEN       = __ENV.TOKEN || 'load-test-token';
const FAST_WEIGHT = 0.6;   // 60% fast mode (short prompts)
const PRO_WEIGHT  = 0.3;   // 30% pro mode
const WS_WEIGHT   = 0.10;  // 10% WebSocket connections

const HEADERS = {
  'Content-Type': 'application/json',
  'Authorization': `Bearer ${TOKEN}`,
  'X-Correlation-ID': `k6-${Date.now()}`,
};

// ── Test Scenarios ────────────────────────────────────────────
export const options = {
  scenarios: {

    // Scenario 1: Ramp to 1k CCU and hold (baseline validation)
    ramp_to_1k: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '2m', target: 1000 },
        { duration: '5m', target: 1000 },  // Hold at 1k
        { duration: '1m', target: 0 },
      ],
      gracefulRampDown: '30s',
    },

    // Scenario 2: 5k spike after baseline is proven
    spike_5k: {
      executor: 'ramping-vus',
      startTime: '9m',   // Wait for scenario 1 to settle
      stages: [
        { duration: '30s', target: 5000 },  // Fast ramp to 5k
        { duration: '3m',  target: 5000 },  // Hold at 5k
        { duration: '1m',  target: 0 },     // Ramp down
      ],
      gracefulRampDown: '30s',
    },

    // Scenario 3: WebSocket connection flood (10% of users)
    ws_connections: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '2m', target: 200 },
        { duration: '10m', target: 200 },   // Hold 200 WS connections throughout
        { duration: '1m', target: 0 },
      ],
      exec: 'wsScenario',
    },
  },

  thresholds: {
    // SLO: 95th percentile under 900ms for all requests
    'http_req_duration': ['p(95)<900', 'p(99)<1500'],
    // SLO: Error rate under 1%
    'http_req_failed': ['rate<0.01'],
    // Mode-specific error rates
    'fast_mode_errors': ['rate<0.005'],
    'pro_mode_errors': ['rate<0.01'],
    // Admission rejections should be < 5% of traffic (expected under spike)
    'admission_rejections_503': ['count<5000'],
  },
};

// ── Fast Mode Payload ─────────────────────────────────────────
function fastPayload() {
  return JSON.stringify({
    raw_prompt: `Explain machine learning in simple terms for a beginner. Keep it under 200 words.`,
    target_mode: 'fast',
    audience: 'beginner',
    output_format: 'paragraph',
  });
}

// ── Pro Mode Payload ──────────────────────────────────────────
function proPayload() {
  return JSON.stringify({
    raw_prompt: `Design a scalable microservices architecture for an e-commerce platform
that handles 10k orders per day. Include database design, API gateway, and message queue.`,
    target_mode: 'pro',
    audience: 'senior_engineer',
    output_format: 'structured',
    enable_optimization: false,
  });
}

// ── Default HTTP Scenario ─────────────────────────────────────
export default function () {
  const rand = Math.random();

  if (rand < FAST_WEIGHT) {
    // Fast mode request
    const res = http.post(
      `${BASE_URL}/analyze`,
      fastPayload(),
      { headers: HEADERS, timeout: '2s' }
    );
    fastModeErrors.add(res.status >= 400 && res.status !== 429 && res.status !== 503);
    if (res.status === 503) admissionRejections.add(1);
    check(res, {
      'fast_mode_2xx': (r) => r.status >= 200 && r.status < 300,
      'fast_mode_p95':  (r) => r.timings.duration < 900,
    });

  } else if (rand < FAST_WEIGHT + PRO_WEIGHT) {
    // Pro mode request
    const res = http.post(
      `${BASE_URL}/analyze`,
      proPayload(),
      { headers: HEADERS, timeout: '5s' }
    );
    proModeErrors.add(res.status >= 400 && res.status !== 429 && res.status !== 503);
    if (res.status === 503) admissionRejections.add(1);
    check(res, {
      'pro_mode_2xx': (r) => r.status >= 200 && r.status < 300,
      'pro_mode_p95': (r) => r.timings.duration < 1500,
    });

  } else {
    // Health check (simulates monitoring traffic)
    const res = http.get(`${BASE_URL}/health/live`, { timeout: '1s' });
    check(res, { 'health_live_200': (r) => r.status === 200 });
  }

  sleep(Math.random() * 0.5); // Random think-time 0-500ms
}

// ── WebSocket Scenario ────────────────────────────────────────
export function wsScenario() {
  const url = `ws://${BASE_URL.replace(/^https?:\/\//, '')}/ws/analytics?token=${TOKEN}`;
  const res = ws.connect(url, {}, function (socket) {
    socket.on('open', () => {
      check(socket, { 'ws_connected': () => true });
    });
    socket.on('message', (data) => {
      const msg = JSON.parse(data);
      check(msg, { 'ws_valid_message': (m) => m.type !== undefined });
    });
    socket.on('error', () => {
      wsConnectFailures.add(1);
    });
    // Hold connection for 30s then close
    socket.setTimeout(() => socket.close(), 30000);
  });
  check(res, { 'ws_status_101': (r) => r && r.status === 101 });
  if (res && res.status !== 101) wsConnectFailures.add(1);
}
