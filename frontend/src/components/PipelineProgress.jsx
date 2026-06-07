/**
 * frontend/src/components/PipelineProgress.jsx
 * -----------------------------------------------
 * Real-time pipeline stage progress indicator.
 *
 * Connects via WebSocket and listens for `pipeline_progress` messages,
 * rendering a live stepper that shows:
 *   🔍 Analyzing → 🛡 Safety → 🧠 Refining → ⚡ Generating → ✅ Complete
 *
 * Can also be driven directly via props (for non-WS usage).
 */
import React, { useState, useEffect, useRef, useMemo } from "react";
import { getAccessToken } from "../lib/authToken";

const STAGES = [
  { key: "triage",   icon: "🔍", label: "Analyzing" },
  { key: "safety",   icon: "🛡",  label: "Safety" },
  { key: "refine",   icon: "🧠", label: "Refining" },
  { key: "generate", icon: "⚡", label: "Generating" },
  { key: "evaluate", icon: "📊", label: "Evaluating" },
  { key: "version",  icon: "💾", label: "Versioning" },
  { key: "complete", icon: "✅", label: "Complete" },
];

const WS_URL = import.meta.env.VITE_WS_URL || "ws://localhost:8000/ws";

/**
 * @param {Object} props
 * @param {string} props.clientId  - Client identifier for WS targeting.
 * @param {Object[]} props.stages  - Optional: directly provide stage timeline data.
 * @param {boolean} props.compact  - If true, render inline (no card wrapper).
 */
export default function PipelineProgress({ clientId, stages: propStages, compact = false }) {
  const [currentStage, setCurrentStage] = useState(null);
  const [completedStages, setCompletedStages] = useState(new Set());
  const [detail, setDetail] = useState("");
  const [elapsedMs, setElapsedMs] = useState(0);
  const wsRef = useRef(null);

  // Drive from props if provided (static view)
  useEffect(() => {
    if (propStages && propStages.length > 0) {
      const completed = new Set();
      propStages.forEach((s) => completed.add(s.stage));
      setCompletedStages(completed);
      const last = propStages[propStages.length - 1];
      setCurrentStage(last.stage);
      setDetail(last.detail || "");
      setElapsedMs(last.elapsed_ms || 0);
    }
  }, [propStages]);

  // WebSocket connection for live updates
  useEffect(() => {
    if (!clientId || (propStages && propStages.length > 0)) return;

    const token = getAccessToken() || "";
    // Secure WebSocket: use Sec-WebSocket-Protocol for auth, not query string
    const wsProtocols = token ? ["auth.bearer", `auth.token.${token}`] : undefined;
    const url = wsProtocols
      ? new URL(`${WS_URL}?client_id=${clientId}`, window.location.origin)
      : new URL(`${WS_URL}?client_id=${clientId}`, window.location.origin);

    try {
      const ws = new WebSocket(url.toString(), wsProtocols);
      wsRef.current = ws;

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          if (msg.type !== "pipeline_progress") return;

          setCurrentStage(msg.stage);
          setDetail(msg.detail || "");
          setElapsedMs(msg.elapsed_ms || 0);
          setCompletedStages((prev) => new Set([...prev, msg.stage]));
        } catch { /* non-JSON messages ignored */ }
      };

      ws.onerror = () => {};
      ws.onclose = () => {};

      return () => {
        ws.close();
        wsRef.current = null;
      };
    } catch {
      return () => {};
    }
  }, [clientId, propStages]);

  const stageIndex = useMemo(
    () => STAGES.findIndex((s) => s.key === currentStage),
    [currentStage]
  );

  if (!currentStage) return null;

  const isComplete = currentStage === "complete";
  const isError = currentStage === "error";

  const Wrapper = compact ? React.Fragment : CardWrapper;

  return (
    <Wrapper>
      {/* Progress Bar */}
      <div style={progressBarContainerStyle}>
        <div
          style={{
            ...progressBarFillStyle,
            width: `${isComplete ? 100 : Math.max(5, ((stageIndex + 1) / STAGES.length) * 100)}%`,
            background: isError ? "#ef4444" : isComplete ? "#22c55e" : "linear-gradient(90deg, #3b82f6, #8b5cf6)",
          }}
        />
      </div>

      {/* Stage Stepper */}
      <div style={stepperStyle}>
        {STAGES.map((stage, i) => {
          const isDone = completedStages.has(stage.key);
          const isCurrent = stage.key === currentStage;
          const isFuture = !isDone && !isCurrent;

          return (
            <div
              key={stage.key}
              style={{
                ...stepStyle,
                opacity: isFuture ? 0.35 : 1,
              }}
            >
              <span
                style={{
                  ...stepIconStyle,
                  background: isCurrent
                    ? "rgba(59,130,246,0.2)"
                    : isDone
                    ? "rgba(34,197,94,0.12)"
                    : "transparent",
                  border: isCurrent
                    ? "2px solid #3b82f6"
                    : isDone
                    ? "2px solid #22c55e"
                    : "2px solid #334155",
                  animation: isCurrent ? "pulse 1.5s ease-in-out infinite" : "none",
                }}
              >
                {stage.icon}
              </span>
              <span
                style={{
                  fontSize: 11,
                  color: isCurrent ? "#e2e8f0" : isDone ? "#94a3b8" : "#475569",
                  fontWeight: isCurrent ? 600 : 400,
                }}
              >
                {stage.label}
              </span>
            </div>
          );
        })}
      </div>

      {/* Detail + Elapsed */}
      <div style={detailRowStyle}>
        {detail && (
          <span style={{ fontSize: 11, color: "#64748b", fontStyle: "italic" }}>
            {detail}
          </span>
        )}
        <span style={{ fontSize: 11, color: "#475569", marginLeft: "auto" }}>
          {(elapsedMs / 1000).toFixed(1)}s
        </span>
      </div>

      {/* Pulse Animation */}
      <style>{`
        @keyframes pulse {
          0%, 100% { box-shadow: 0 0 0 0 rgba(59,130,246,0.4); }
          50%       { box-shadow: 0 0 0 8px rgba(59,130,246,0); }
        }
      `}</style>
    </Wrapper>
  );
}

// Card wrapper for non-compact mode
function CardWrapper({ children }) {
  return (
    <div
      style={{
        background: "rgba(15,23,42,0.7)",
        backdropFilter: "blur(8px)",
        border: "1px solid #1e293b",
        borderRadius: 12,
        padding: "16px 20px",
        marginBottom: 16,
      }}
    >
      <div style={{ fontSize: 13, fontWeight: 600, color: "#94a3b8", marginBottom: 12, letterSpacing: 1 }}>
        PIPELINE PROGRESS
      </div>
      {children}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Triage Insights: shows the ExecutionPlan from the triage_report
// ---------------------------------------------------------------------------
export function TriageInsights({ triageReport }) {
  if (!triageReport || Object.keys(triageReport).length === 0) return null;

  const tier = triageReport.tier || "unknown";
  const complexity = triageReport.complexity_score ?? "—";
  const iterations = triageReport.iterations ?? "—";
  const safety = triageReport.safety_depth || "—";
  const modelTier = triageReport.model_tier || "—";
  const mode = triageReport.tradeoff_mode || "auto";
  const failureWarning = triageReport.failure_warning || null;

  const tierColors = {
    utility: "#22c55e",
    standard: "#f59e0b",
    reasoning: "#8b5cf6",
  };

  return (
    <div
      style={{
        background: "rgba(15,23,42,0.6)",
        border: "1px solid #1e293b",
        borderRadius: 10,
        padding: "12px 16px",
        marginBottom: 12,
      }}
    >
      <div style={{ fontSize: 12, fontWeight: 600, color: "#94a3b8", marginBottom: 10, letterSpacing: 1 }}>
        ⚡ TRIAGE DECISION
      </div>

      {failureWarning && (
        <div
          style={{
            background: "rgba(239,68,68,0.1)",
            border: "1px solid rgba(239,68,68,0.3)",
            borderRadius: 6,
            padding: "6px 10px",
            fontSize: 11,
            color: "#fca5a5",
            marginBottom: 8,
          }}
        >
          ⚠️ {failureWarning}
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8 }}>
        <MetricChip label="Tier" value={tier.toUpperCase()} color={tierColors[tier] || "#94a3b8"} />
        <MetricChip label="Complexity" value={`${typeof complexity === 'number' ? (complexity * 100).toFixed(0) : complexity}%`} />
        <MetricChip label="Iterations" value={iterations} />
        <MetricChip label="Safety" value={safety} />
        <MetricChip label="Model" value={modelTier} />
        <MetricChip label="Mode" value={mode} />
      </div>
    </div>
  );
}

function MetricChip({ label, value, color = "#e2e8f0" }) {
  return (
    <div style={{ textAlign: "center" }}>
      <div style={{ fontSize: 10, color: "#64748b", textTransform: "uppercase", letterSpacing: 0.5 }}>{label}</div>
      <div style={{ fontSize: 14, fontWeight: 600, color, marginTop: 2 }}>{value}</div>
    </div>
  );
}


// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------
const progressBarContainerStyle = {
  height: 4,
  background: "#1e293b",
  borderRadius: 4,
  overflow: "hidden",
  marginBottom: 16,
};

const progressBarFillStyle = {
  height: "100%",
  borderRadius: 4,
  transition: "width 0.4s ease-out, background 0.3s",
};

const stepperStyle = {
  display: "flex",
  justifyContent: "space-between",
  alignItems: "flex-start",
  gap: 4,
  marginBottom: 8,
};

const stepStyle = {
  display: "flex",
  flexDirection: "column",
  alignItems: "center",
  gap: 4,
  flex: 1,
  transition: "opacity 0.3s",
};

const stepIconStyle = {
  width: 32,
  height: 32,
  borderRadius: "50%",
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  fontSize: 15,
  transition: "all 0.3s",
};

const detailRowStyle = {
  display: "flex",
  justifyContent: "space-between",
  alignItems: "center",
  marginTop: 4,
};
