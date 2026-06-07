import http from "k6/http";
import { check, sleep } from "k6";
import { Counter, Rate } from "k6/metrics";

const BASE_URL = __ENV.BASE_URL || "http://127.0.0.1:8000";
const PROFILE = (__ENV.PROFILE || "smoke").toLowerCase();
const TOKEN = __ENV.AUTH_TOKEN || "";

function normalizeBearerToken(token) {
  const value = (token || "").trim();
  if (!value) return "";
  return /^Bearer\s+/i.test(value) ? value : `Bearer ${value}`;
}

const correctnessFailures = new Counter("correctness_failures");
const responseErrors = new Rate("response_errors");
const contractFailures = new Rate("contract_failures");

const PROFILE_CONFIG = {
  smoke: { vus: 10, duration: "2m", p95Ms: 3000, failRate: 0.03, contractFailRate: 0.01 },
  baseline: { vus: 40, duration: "5m", p95Ms: 3000, failRate: 0.03, contractFailRate: 0.01 },
  stress: { vus: 120, duration: "7m", p95Ms: 4500, failRate: 0.03, contractFailRate: 0.02 },
  spike: {
    stages: [
      { duration: "30s", target: 20 },
      { duration: "60s", target: 180 },
      { duration: "90s", target: 20 },
    ],
    p95Ms: 5000,
    failRate: 0.04,
    contractFailRate: 0.03,
  },
  soak: { vus: 50, duration: "30m", p95Ms: 3500, failRate: 0.03, contractFailRate: 0.01 },
  scale: { vus: 500, duration: "10m", p95Ms: 4000, failRate: 0.05, contractFailRate: 0.02 },
  breakpoint: {
    stages: [
      { duration: "5m", target: 500 },
      { duration: "5m", target: 1000 },
      { duration: "5m", target: 2000 },
    ],
    p95Ms: 6000,
    failRate: 0.10,
    contractFailRate: 0.05,
  },
  rampage: {
    stages: [
      { duration: "60s", target: 1200 },
      { duration: "120s", target: 1200 },
      { duration: "60s", target: 0 },
    ],
    p95Ms: 5000,
    failRate: 0.08,
    contractFailRate: 0.04,
  },
};

const selected = PROFILE_CONFIG[PROFILE] || PROFILE_CONFIG.smoke;
export const options = selected.stages
  ? {
      stages: selected.stages,
      thresholds: {
        http_req_failed: [`rate<${selected.failRate}`],
        http_req_duration: [`p(95)<${selected.p95Ms}`],
        contract_failures: [`rate<${selected.contractFailRate}`],
      },
    }
  : {
      vus: selected.vus,
      duration: selected.duration,
      thresholds: {
        http_req_failed: [`rate<${selected.failRate}`],
        http_req_duration: [`p(95)<${selected.p95Ms}`],
        contract_failures: [`rate<${selected.contractFailRate}`],
      },
    };

const payloadTemplates = [
  {
    raw_prompt: "Design a secure, scalable prompt optimization backend with clear rollout steps.",
    audience: "platform engineers",
    output_format: "architecture plan",
    tone: "technical",
    target_mode: "architect",
    enable_optimization: true,
  },
  {
    raw_prompt: "Improve this customer support prompt to reduce escalation rate.",
    audience: "support operations",
    output_format: "playbook",
    tone: "professional",
    target_mode: "pro",
    enable_optimization: true,
  },
  {
    raw_prompt: "Make this prompt clearer for a quick chatbot answer.",
    audience: "general users",
    output_format: "concise answer",
    tone: "clear",
    target_mode: "fast",
    enable_optimization: false,
  },
];

function headers() {
  const base = { "Content-Type": "application/json", "X-Loadtest-Bypass": "1" };
  const authHeader = normalizeBearerToken(TOKEN);
  if (authHeader) base.Authorization = authHeader;
  return base;
}

export default function () {
  const payload = payloadTemplates[Math.floor(Math.random() * payloadTemplates.length)];
  const res = http.post(`${BASE_URL}/analyze-prompt`, JSON.stringify(payload), {
    headers: headers(),
    timeout: "30s",
  });

  const okStatus = check(res, {
    "status is 200 or 429": (r) => r.status === 200 || r.status === 429,
  });
  responseErrors.add(!okStatus);

  let body = null;
  try {
    body = res.json();
  } catch (_) {
    correctnessFailures.add(1);
    sleep(0.2);
    return;
  }

  const isDirectResult =
    res.status === 200 &&
    body &&
    typeof body.best_prompt === "string" &&
    typeof body.execution_mode === "string" &&
    body.analysis &&
    typeof body.analysis.task_type === "string" &&
    body.cost_estimate &&
    body.mode_compliance &&
    body.predictability_report;
  const isStructuredThrottle = res.status === 429 && body && typeof body.detail === "string";

  const correctnessOk = check(body, {
    "returns direct result or structured throttle": () => isDirectResult || isStructuredThrottle,
    "successful result includes quality metadata": () =>
      res.status !== 200 ||
      Boolean(body.debugger_report && body.compression_report && Array.isArray(body.scorecards)),
  });
  if (!correctnessOk) {
    correctnessFailures.add(1);
    contractFailures.add(true);
  } else {
    contractFailures.add(false);
  }

  sleep(0.2);
}

