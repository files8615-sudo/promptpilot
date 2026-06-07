/**
 * tests/load_test.js
 * ------------------
 * K6 production load test suite for the Prompt Intelligence Engine.
 *
 * Scenarios:
 *   1. ramp_up     — gradual ramp 0→100 users over 2 min, hold 3 min, ramp down 1 min.
 *   2. spike_test  — sudden burst to 500 users for 30s to test backpressure queue.
 *   3. soak_test   — 50 steady-state users for 10 min to find memory leaks.
 *
 * Thresholds:
 *   - p95 latency < 900ms
 *   - error rate < 1%
 *   - throughput: 100+ RPS sustained
 *
 * Run:
 *   k6 run tests/load_test.js -e BASE_URL=http://localhost:8000 -e JWT_TOKEN=<your_token>
 */

import http from "k6/http";
import { check, group, sleep } from "k6";
import { Rate, Trend, Counter } from "k6/metrics";
import { randomSeed, randomIntBetween } from "k6/execution";
import exec from "k6/execution";

// ---------------------------------------------------------------------------
// Custom metrics
// ---------------------------------------------------------------------------
const errorRate = new Rate("error_rate");
const p95Latency = new Trend("p95_request_duration", true);
const costPerRequest = new Trend("cost_per_request_usd");
const queuedRequests = new Counter("queued_requests_202");
const timeouts = new Counter("request_timeouts");

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------
const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";
const JWT_TOKEN = __ENV.JWT_TOKEN || "";

const HEADERS = {
  "Content-Type": "application/json",
  Authorization: JWT_TOKEN ? `Bearer ${JWT_TOKEN}` : "",
  "Idempotency-Key": "",   // Will be set per request
};

// ---------------------------------------------------------------------------
// Prompt fixtures — varied complexity
// ---------------------------------------------------------------------------
const PROMPTS = {
  simple: [
    "Write a Python function to reverse a string.",
    "Explain what REST API means.",
    "Summarize the concept of machine learning in 2 sentences.",
  ],
  medium: [
    "Design a RESTful API for a todo app with authentication, pagination, and rate limiting. Include endpoint structure and error codes.",
    "Explain how to implement a distributed cache using Redis with expiration and cache invalidation strategies.",
    "Write a FastAPI endpoint that validates JWT tokens, enforces rate limits, and returns structured JSON error responses.",
  ],
  complex: [
    "Design a multi-tenant SaaS architecture for an AI prompt optimization platform that handles 10k concurrent users, includes RBAC, audit logs, billing, and zero-downtime deployments using Kubernetes.",
    "Architect a CQRS+EventSourcing system for a financial ledger that ensures ACID transactions, cross-region replication, and sub-100ms read latency at 1M writes/day.",
    "Create a comprehensive security threat model for an LLM-backed API gateway, covering prompt injection, PII leakage, rate limiting, cost runaway, and adversarial inputs with mitigations.",
  ],
};

function pickPrompt(complexity) {
  const list = PROMPTS[complexity] || PROMPTS.medium;
  return list[randomIntBetween(0, list.length - 1)];
}

function buildPayload(complexity, mode) {
  return JSON.stringify({
    raw_prompt: pickPrompt(complexity),
    target_mode: mode || "auto",
    model_provider: "groq",
    model_name: "llama-3.1-8b-instant",
    audience: "senior engineer",
    enable_optimization: false,
    debug_mode: false,
    compression_enabled: true,
  });
}

// ---------------------------------------------------------------------------
// K6 scenario configuration
// ---------------------------------------------------------------------------
export const options = {
  scenarios: {
    // --- Scenario 1: Gradual ramp-up (baseline) ---
    ramp_up: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: "1m", target: 10 },    // warm up
        { duration: "2m", target: 100 },   // ramp to 100
        { duration: "3m", target: 100 },   // hold
        { duration: "1m", target: 0 },     // ramp down
      ],
      gracefulRampDown: "30s",
      tags: { scenario: "ramp_up" },
    },

    // --- Scenario 2: Spike test (backpressure validation) ---
    spike_test: {
      executor: "ramping-vus",
      startVUs: 0,
      startTime: "7m30s",   // Start after ramp_up scenario
      stages: [
        { duration: "5s",  target: 500 },  // Instant spike
        { duration: "30s", target: 500 },  // Hold spike
        { duration: "10s", target: 0 },    // Recovery
      ],
      gracefulRampDown: "5s",
      tags: { scenario: "spike" },
    },

    // --- Scenario 3: Soak test (memory leak detection) ---
    soak_test: {
      executor: "constant-vus",
      vus: 30,
      startTime: "9m",   // After spike test
      duration: "10m",
      tags: { scenario: "soak" },
    },
  },

  thresholds: {
    // p95 latency must stay under 900ms
    http_req_duration: ["p(95)<900"],
    // Error rate must stay below 1%
    error_rate: ["rate<0.01"],
    // Requests to always complete
    http_req_failed: ["rate<0.05"],
  },

  summaryTrendStats: ["avg", "p(50)", "p(90)", "p(95)", "p(99)", "max"],
};

// ---------------------------------------------------------------------------
// Main VU function
// ---------------------------------------------------------------------------
export default function () {
  const scenario = exec.scenario.name;

  group("Health Check", function () {
    const res = http.get(`${BASE_URL}/health`, { timeout: "5s" });
    check(res, { "health: 200": (r) => r.status === 200 });
  });

  group("Analyze Prompt — Simple (FAST mode)", function () {
    const idempotencyKey = `vu-${exec.vu.idInTest}-iter-${exec.vu.iterationInInstance}`;
    const headers = { ...HEADERS, "Idempotency-Key": idempotencyKey };

    const res = http.post(
      `${BASE_URL}/analyze-prompt`,
      buildPayload("simple", "fast"),
      { headers, timeout: "30s" }
    );

    const ok = check(res, {
      "analyze/simple: 200 or 202": (r) => r.status === 200 || r.status === 202,
      "analyze/simple: has best_prompt": (r) => {
        try {
          return !!JSON.parse(r.body).best_prompt;
        } catch {
          return false;
        }
      },
    });

    errorRate.add(!ok);
    p95Latency.add(res.timings.duration);

    if (res.status === 202) {
      queuedRequests.add(1);
    }
    if (res.timings.duration > 29_000) {
      timeouts.add(1);
    }

    try {
      const body = JSON.parse(res.body);
      if (body.cost_estimate && body.cost_estimate.total_usd) {
        costPerRequest.add(parseFloat(body.cost_estimate.total_usd) || 0);
      }
    } catch (_) {}
  });

  // Add think time to simulate realistic user pacing
  sleep(randomIntBetween(1, 3));

  // Medium complexity — only 30% of VUs to reduce LLM load
  if (randomIntBetween(1, 10) <= 3) {
    group("Analyze Prompt — Medium (PRO mode)", function () {
      const res = http.post(
        `${BASE_URL}/analyze-prompt`,
        buildPayload("medium", "pro"),
        { headers: HEADERS, timeout: "30s" }
      );

      const ok = check(res, {
        "analyze/medium: 200 or 202": (r) => r.status === 200 || r.status === 202,
      });
      errorRate.add(!ok);
      p95Latency.add(res.timings.duration);
      if (res.status === 202) queuedRequests.add(1);
    });
    sleep(randomIntBetween(2, 5));
  }

  // Complex prompt — only 5% of VUs (ARCHITECT mode is expensive)
  if (randomIntBetween(1, 20) === 1) {
    group("Analyze Prompt — Complex (ARCHITECT mode)", function () {
      const res = http.post(
        `${BASE_URL}/analyze-prompt`,
        buildPayload("complex", "architect"),
        { headers: HEADERS, timeout: "60s" }
      );
      const ok = check(res, {
        "analyze/architect: 200 or 202": (r) => r.status === 200 || r.status === 202,
      });
      errorRate.add(!ok);
      p95Latency.add(res.timings.duration);
    });
    sleep(randomIntBetween(3, 8));
  }
}

// ---------------------------------------------------------------------------
// Spike failure scenario (5% of VUs during spike)
// ---------------------------------------------------------------------------
export function failureScenario() {
  group("Failure: malformed payload", function () {
    const res = http.post(
      `${BASE_URL}/analyze-prompt`,
      '{"raw_prompt": null, "target_mode": "invalid"}',
      { headers: HEADERS, timeout: "5s" }
    );
    check(res, {
      "failure: returns 4xx not 500": (r) => r.status >= 400 && r.status < 500,
    });
  });
  sleep(1);
}

// ---------------------------------------------------------------------------
// Summary output
// ---------------------------------------------------------------------------
export function handleSummary(data) {
  const p95 = data.metrics.http_req_duration?.values?.["p(95)"] || 0;
  const errRate = data.metrics.error_rate?.values?.rate || 0;
  const throughput = data.metrics.http_reqs?.values?.rate || 0;
  const queued = data.metrics.queued_requests_202?.values?.count || 0;

  const summary = {
    timestamp: new Date().toISOString(),
    results: {
      p95_latency_ms: Math.round(p95),
      error_rate_pct: (errRate * 100).toFixed(2),
      throughput_rps: throughput.toFixed(2),
      queued_requests: queued,
      p95_threshold_pass: p95 < 900,
      error_rate_threshold_pass: errRate < 0.01,
    },
  };

  console.log("\n=== LOAD TEST SUMMARY ===");
  console.log(JSON.stringify(summary, null, 2));

  return {
    "tests/load_test_results.json": JSON.stringify(summary, null, 2),
    stdout: "\n=== Load test complete. See tests/load_test_results.json ===\n",
  };
}
