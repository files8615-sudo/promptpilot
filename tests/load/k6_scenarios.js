import http from "k6/http";
import { check } from "k6";
import { Rate } from "k6/metrics";

const phase = __ENV.PHASE || "ramp_hold";
const baseUrl = __ENV.BASE_URL || "http://127.0.0.1:8000";
const endpoint = __ENV.ENDPOINT || "/analyze-prompt";
const p95Threshold = Number(__ENV.P95_MS || 1200);
const p99Threshold = Number(__ENV.P99_MS || 2500);
const errorRateMax = Number(__ENV.ERROR_RATE_MAX || 0.01);
const queueAcceptanceMin = Number(__ENV.QUEUE_ACCEPTANCE_MIN || 0.98);

const acceptedRate = new Rate("accepted_rate");

function getPhaseExecutor() {
  if (phase === "baseline_staged") {
    let stages = [
      { target: 100, duration: "45s" },
      { target: 300, duration: "45s" },
      { target: 600, duration: "60s" },
      { target: 1000, duration: "75s" },
    ];
    try {
      if (__ENV.STAGES_JSON) {
        const parsed = JSON.parse(__ENV.STAGES_JSON);
        if (Array.isArray(parsed) && parsed.length > 0) {
          stages = parsed;
        }
      }
    } catch (_e) {
      // Keep defaults when STAGES_JSON is malformed.
    }
    return {
      baseline_staged: {
        executor: "ramping-arrival-rate",
        timeUnit: "1s",
        startRate: Number(__ENV.START_RATE || 100),
        preAllocatedVUs: Number(__ENV.PRE_ALLOCATED_VUS || 200),
        maxVUs: Number(__ENV.MAX_VUS || 2500),
        stages,
      },
    };
  }

  if (phase === "ramp_hold") {
    return {
      ramp_and_hold: {
        executor: "ramping-arrival-rate",
        timeUnit: "1s",
        startRate: Number(__ENV.START_RATE || 100),
        preAllocatedVUs: Number(__ENV.PRE_ALLOCATED_VUS || 200),
        maxVUs: Number(__ENV.MAX_VUS || 2500),
        stages: [
          {
            target: Number(__ENV.TARGET_RATE || 1000),
            duration: __ENV.RAMP_DURATION || "2m",
          },
          {
            target: Number(__ENV.TARGET_RATE || 1000),
            duration: __ENV.HOLD_DURATION || "3m",
          },
        ],
      },
    };
  }

  return {
    spike_or_soak: {
      executor: "constant-arrival-rate",
      timeUnit: "1s",
      rate: Number(__ENV.TARGET_RATE || (phase === "spike" ? 1400 : 750)),
      duration: __ENV.DURATION || (phase === "spike" ? "60s" : "10m"),
      preAllocatedVUs: Number(__ENV.PRE_ALLOCATED_VUS || 200),
      maxVUs: Number(__ENV.MAX_VUS || (phase === "spike" ? 2800 : 2200)),
    },
  };
}

export const options = {
  scenarios: getPhaseExecutor(),
  thresholds: {
    http_req_failed: [`rate<${errorRateMax}`],
    http_req_duration: [`p(95)<${p95Threshold}`, `p(99)<${p99Threshold}`],
    accepted_rate: [`rate>${queueAcceptanceMin}`],
  },
};

export default function () {
  const payload = JSON.stringify({
    raw_prompt: `Load test prompt ${Math.random().toString(36).slice(2, 10)}`,
    target_mode: "pro",
    bypass_cache: true,
  });

  const params = {
    headers: {
      "Content-Type": "application/json",
      // Use a real service token — X-Loadtest-Bypass was removed as a security fix.
      // Set API_BEARER_TOKEN env var when running k6: k6 run -e API_BEARER_TOKEN=<token> ...
      "Authorization": `Bearer ${__ENV.API_BEARER_TOKEN || ""}`,
    },
    timeout: "30s",
  };

  const res = http.post(`${baseUrl}${endpoint}`, payload, params);

  let body = {};
  try {
    body = res.json();
  } catch (_e) {
    body = {};
  }

  const isAccepted =
    (res.status === 200 &&
      typeof body === "object" &&
      typeof body.best_prompt === "string" &&
      body.analysis &&
      typeof body.analysis.task_type === "string") ||
    (res.status === 429 && typeof body.detail === "string");
  acceptedRate.add(isAccepted);

  check(res, {
    "status is 200": (r) => r.status === 200,
    "returns direct result or throttle": () => isAccepted,
  });
}
