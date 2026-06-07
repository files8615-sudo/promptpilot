import ws from "k6/ws";
import { check } from "k6";
import { Counter, Trend, Rate } from "k6/metrics";
import { randomSeed } from "k6";

randomSeed(42);

const WS_BASE = (__ENV.WS_BASE || "ws://127.0.0.1:8000").replace(/\/$/, "");
const PROFILE = (__ENV.PROFILE || "smoke").toLowerCase();
const AUTH_TOKEN = __ENV.AUTH_TOKEN || "";

function normalizeRawToken(token) {
  const value = (token || "").trim();
  if (!value) return "";
  return value.replace(/^Bearer\s+/i, "");
}

const streamErrors = new Rate("stream_errors");
const streamCorruption = new Counter("stream_corruption");
const wsContractFailures = new Rate("ws_contract_failures");
const wsParityFailures = new Rate("ws_parity_failures");
const firstChunkLatency = new Trend("ws_first_chunk_ms");
const completionLatency = new Trend("ws_completion_ms");

const PROFILE_OPTIONS = {
  smoke: { vus: 5, iterations: 40, firstChunkP95: 3000, completionP95: 8000, streamErrRate: 0.03 },
  baseline: { vus: 20, iterations: 240, firstChunkP95: 3500, completionP95: 10000, streamErrRate: 0.03 },
  stress: { vus: 60, iterations: 720, firstChunkP95: 4500, completionP95: 12000, streamErrRate: 0.04 },
  spike: { vus: 80, iterations: 800, firstChunkP95: 5000, completionP95: 14000, streamErrRate: 0.05 },
  soak: { vus: 30, iterations: 1200, firstChunkP95: 4000, completionP95: 11000, streamErrRate: 0.03 },
  scale: { vus: 200, iterations: 5000, firstChunkP95: 4500, completionP95: 12000, streamErrRate: 0.04 },
  breakpoint: { vus: 500, iterations: 10000, firstChunkP95: 6000, completionP95: 18000, streamErrRate: 0.08 },
  rampage: { vus: 400, iterations: 6000, firstChunkP95: 5500, completionP95: 15000, streamErrRate: 0.06 },
};

const selected = PROFILE_OPTIONS[PROFILE] || PROFILE_OPTIONS.smoke;
export const options = {
  vus: selected.vus,
  iterations: selected.iterations,
  thresholds: {
    stream_errors: [`rate<${selected.streamErrRate}`],
    ws_first_chunk_ms: [`p(95)<${selected.firstChunkP95}`],
    ws_completion_ms: [`p(95)<${selected.completionP95}`],
    ws_contract_failures: ["rate<0.02"],
    ws_parity_failures: ["rate==0"],
  },
};

const prompts = [
  "Design architecture prompt for resilient distributed inference pipeline.",
  "Optimize prompt for customer onboarding assistant with measurable outcomes.",
  "Generate concise prompt for debugging API timeout issue.",
];

export default function () {
  const start = Date.now();
  const prompt = prompts[Math.floor(Math.random() * prompts.length)];
  let firstChunkAt = 0;
  let finalText = "";
  let doneSeen = false;
  let analysisPayload = null;
  let donePayload = null;

  const res = ws.connect(
    `${WS_BASE}/ws/inline-optimize`,
    { headers: { "X-Loadtest-Bypass": "1" } },
    function (socket) {
    socket.on("open", function () {
      const payload = JSON.stringify({
        raw_prompt: prompt,
        target_mode: "architect",
        enable_optimization: true,
        bypass_cache: true,
        compression_enabled: true,
        debug_mode: true,
        loadtest_bypass: true,
        token: normalizeRawToken(AUTH_TOKEN),
      });
      socket.send(payload);
    });

    socket.on("message", function (msg) {
      let data = null;
      try {
        data = JSON.parse(msg);
      } catch (_) {
        streamErrors.add(true);
        socket.close();
        return;
      }

      if (data.type === "chunk") {
        if (!firstChunkAt) {
          firstChunkAt = Date.now();
          firstChunkLatency.add(firstChunkAt - start);
        }
        finalText += data.delta || "";
      } else if (data.type === "done") {
        doneSeen = true;
        donePayload = data;
        completionLatency.add(Date.now() - start);
        socket.close();
      } else if (data.type === "analysis") {
        analysisPayload = data;
      } else if (data.type === "error") {
        streamErrors.add(true);
        socket.close();
      }
    });

    socket.setTimeout(function () {
      streamErrors.add(true);
      socket.close();
    }, 15000);
    }
  );

  const ok = check(res, {
    "websocket upgrade status 101": (r) => r && r.status === 101,
  });
  streamErrors.add(!ok || !doneSeen);

  // Simple corruption detector for merged words observed in prior regressions.
  if (/(cGoal|Aystem|Sade|Prompcy)/.test(finalText)) {
    streamCorruption.add(1);
  }

  const contractOk = Boolean(
    analysisPayload &&
      analysisPayload.task_type &&
      analysisPayload.mode_compliance &&
      analysisPayload.compression_report &&
      analysisPayload.predictability_report &&
      donePayload &&
      donePayload.task_type &&
      donePayload.mode_compliance &&
      donePayload.compression_report &&
      donePayload.predictability_report
  );
  wsContractFailures.add(!contractOk);

  const parityOk =
    contractOk &&
    analysisPayload.task_type === donePayload.task_type &&
    analysisPayload.mode_compliance.mode_effective === donePayload.mode_compliance.mode_effective &&
    typeof analysisPayload.predictability_report.consistency_pct === "number" &&
    typeof donePayload.predictability_report.consistency_pct === "number";
  wsParityFailures.add(!parityOk);
}

