/**
 * frontend/src/components/GovernanceDashboard.jsx
 * ------------------------------------------------
 * Prompt Governance UX — Production React component.
 *
 * Features:
 *  - Prompt History (paginated, filterable)
 *  - Replay System (re-run any past request)
 *  - Diff View (before vs after prompt transformation)
 *  - Cost per Request (with budget mode indicator)
 *  - Optimization Steps timeline
 *  - Loading states, retry UI, error boundaries
 */
import React, { useState, useEffect, useCallback, useMemo } from "react";
import PipelineProgress, { TriageInsights } from "./PipelineProgress";
import { authHeaders } from "../lib/authToken";

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------
const API_BASE = import.meta.env.VITE_API_URL || "http://localhost:8000";
const PAGE_SIZE = 10;

const BUDGET_MODES = {
  normal:       { label: "Normal",       color: "#22c55e", icon: "✅" },
  conservative: { label: "Conservative", color: "#f59e0b", icon: "⚠️" },
  critical:     { label: "Critical",     color: "#ef4444", icon: "🔴" },
};

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function getBudgetMode(costUsd) {
  if (costUsd > 0.05) return "critical";
  if (costUsd > 0.02) return "conservative";
  return "normal";
}

function formatCost(usd) {
  if (!usd) return "$0.0000";
  return `$${parseFloat(usd).toFixed(4)}`;
}

function timeAgo(isoString) {
  const diff = Date.now() - new Date(isoString).getTime();
  const m = Math.floor(diff / 60000);
  const h = Math.floor(m / 60);
  const d = Math.floor(h / 24);
  if (d > 0) return `${d}d ago`;
  if (h > 0) return `${h}h ago`;
  if (m > 0) return `${m}m ago`;
  return "just now";
}

function scoreColor(score) {
  if (score >= 80) return "#22c55e";
  if (score >= 60) return "#f59e0b";
  return "#ef4444";
}

// ---------------------------------------------------------------------------
// DiffView: inline diff of original vs refined prompt
// ---------------------------------------------------------------------------
function DiffView({ original, refined }) {
  const origLines = (original || "").split("\n");
  const refLines  = (refined  || "").split("\n");
  const maxLen = Math.max(origLines.length, refLines.length);

  return (
    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, fontFamily: "monospace", fontSize: 12 }}>
      <div>
        <div style={{ fontWeight: 700, marginBottom: 4, color: "#ef4444" }}>— Before</div>
        {origLines.map((line, i) => (
          <div
            key={i}
            style={{
              background: refLines[i] !== line ? "rgba(239,68,68,0.12)" : "transparent",
              padding: "1px 4px",
              borderRadius: 3,
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
            }}
          >
            {line || " "}
          </div>
        ))}
      </div>
      <div>
        <div style={{ fontWeight: 700, marginBottom: 4, color: "#22c55e" }}>+ After</div>
        {refLines.map((line, i) => (
          <div
            key={i}
            style={{
              background: origLines[i] !== line ? "rgba(34,197,94,0.12)" : "transparent",
              padding: "1px 4px",
              borderRadius: 3,
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
            }}
          >
            {line || " "}
          </div>
        ))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// OptimizationTimeline
// ---------------------------------------------------------------------------
function OptimizationTimeline({ steps }) {
  if (!steps || steps.length === 0) return null;
  return (
    <ol style={{ paddingLeft: 20, margin: 0 }}>
      {steps.map((step, i) => (
        <li key={i} style={{ marginBottom: 6, fontSize: 13, color: "#94a3b8" }}>
          <span style={{ color: "#60a5fa", fontWeight: 600 }}>{i + 1}.</span> {step}
        </li>
      ))}
    </ol>
  );
}

// ---------------------------------------------------------------------------
// ScoreBadge
// ---------------------------------------------------------------------------
function ScoreBadge({ score, label }) {
  const color = scoreColor(score || 0);
  return (
    <span
      title={label}
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 4,
        background: `${color}22`,
        border: `1px solid ${color}`,
        borderRadius: 6,
        padding: "2px 8px",
        fontSize: 12,
        fontWeight: 700,
        color,
      }}
    >
      {score ?? "—"}/100
    </span>
  );
}

// ---------------------------------------------------------------------------
// ThumbsFeedback: HITL thumbs up/down inline component
// ---------------------------------------------------------------------------
function ThumbsFeedback({ versionId }) {
  const [sent, setSent] = React.useState(null);
  const [busy, setBusy] = React.useState(false);

  const send = async (rating) => {
    if (busy || sent) return;
    setBusy(true);
    try {
      await fetch(`${API_BASE}/api/v1/feedback`, {
        method: "POST",
        headers: {
          ...authHeaders(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ version_id: versionId, rating }),
      });
      setSent(rating);
    } catch { /* swallow */ }
    setBusy(false);
  };

  if (sent) return <span style={{ fontSize: 16 }}>{sent === "up" ? "👍" : "👎"}</span>;

  return (
    <span style={{ display: "inline-flex", gap: 4 }}>
      <button onClick={() => send("up")}  disabled={busy} style={thumbBtnStyle} title="Good result">👍</button>
      <button onClick={() => send("down")} disabled={busy} style={thumbBtnStyle} title="Bad result">👎</button>
    </span>
  );
}

const thumbBtnStyle = {
  background: "transparent", border: "1px solid #334155", borderRadius: 6,
  cursor: "pointer", fontSize: 14, padding: "2px 6px", transition: "background 0.15s",
};

// ---------------------------------------------------------------------------
// BudgetBadge
// ---------------------------------------------------------------------------
function BudgetBadge({ costUsd, budgetSuppressionActive }) {
  const mode = budgetSuppressionActive ? "conservative" : getBudgetMode(parseFloat(costUsd) || 0);
  const cfg  = BUDGET_MODES[mode];
  return (
    <span
      title={budgetSuppressionActive ? "Budget mode: Cost-Saving (Suppressed)" : `Budget mode: ${cfg.label}`}
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 4,
        background: `${cfg.color}22`,
        border: `1px solid ${cfg.color}`,
        borderRadius: 6,
        padding: "2px 8px",
        fontSize: 12,
        fontWeight: 700,
        color: cfg.color,
      }}
    >
      {budgetSuppressionActive && <span title="Cost-Saving Mode Active" style={{marginRight: 4}}>📉</span>}
      {cfg.icon} {budgetSuppressionActive ? "Cost-Saving" : cfg.label} · {formatCost(costUsd)}
    </span>
  );
}

// ---------------------------------------------------------------------------
// VersionRow
// ---------------------------------------------------------------------------
function VersionRow({ version, onReplay, onSelect, isSelected }) {
  const costUsd = version.cost_estimate?.total_usd || 0;
  const score   = version.scoring_engine?.total_score || version.score || null;

  return (
    <tr
      onClick={() => onSelect(version)}
      style={{
        cursor: "pointer",
        background: isSelected ? "rgba(96,165,250,0.08)" : "transparent",
        transition: "background 0.15s",
      }}
    >
      <td style={tdStyle}>
        <code style={{ fontSize: 11, color: "#94a3b8" }}>
          {(version.version_id || version.id || "").slice(0, 12)}…
        </code>
      </td>
      <td style={tdStyle}>
        <span style={{ fontSize: 13 }}>
          {(version.prompt_text || version.best_prompt || "").slice(0, 60)}…
        </span>
      </td>
      <td style={tdStyle}>
        <ScoreBadge score={score} label="Quality score" />
      </td>
      <td style={tdStyle}>
        <BudgetBadge costUsd={costUsd} budgetSuppressionActive={version.cost_estimate?.budget_suppression_active} />
      </td>
      <td style={tdStyle} title={version.created_at}>
        <span style={{ fontSize: 12, color: "#64748b" }}>{timeAgo(version.created_at)}</span>
      </td>
      <td style={tdStyle}>
        <button
          onClick={(e) => { e.stopPropagation(); onReplay(version); }}
          style={replayBtnStyle}
          title="Replay this exact request"
        >
          ↺ Replay
        </button>
        <ThumbsFeedback versionId={version.version_id || version.id} />
      </td>
    </tr>
  );
}

// ---------------------------------------------------------------------------
// DetailPanel
// ---------------------------------------------------------------------------
function DetailPanel({ version, onClose, onReplay, replayState }) {
  if (!version) return null;

  const costUsd = version.cost_estimate?.total_usd || 0;
  const score   = version.scoring_engine?.total_score || null;
  const optSteps = version.workflow_steps || [];
  const originalPrompt = version.original_prompt || version.prompt_text || "";
  const refinedPrompt  = version.best_prompt || "";

  return (
    <div style={panelStyle}>
      {/* Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <h3 style={{ margin: 0, color: "#f1f5f9", fontSize: 16 }}>
          Version Detail
          <code style={{ fontSize: 11, color: "#64748b", marginLeft: 10 }}>
            {(version.version_id || version.id || "").slice(0, 16)}
          </code>
          { (version.domain || version.analysis_domain) && (
            <span style={{ 
              marginLeft: 12, 
              padding: "2px 8px", 
              background: "rgba(96, 165, 250, 0.15)", 
              color: "#60a5fa", 
              borderRadius: 4, 
              fontSize: 12, 
              textTransform: "uppercase" 
            }}>
              {version.domain || version.analysis_domain}
            </span>
          )}
        </h3>
        <button onClick={onClose} style={closeBtnStyle}>✕</button>
      </div>

      {/* Triage Insights */}
      {version.triage_report && (
        <TriageInsights triageReport={version.triage_report} />
      )}

      {/* Real-time or static pipeline progress */}
      <PipelineProgress 
        stages={version.workflow_steps?.map(step => ({ stage: "complete", detail: step })) || []} 
        clientId={replayState.loading ? `gov-replay-${version.version_id || version.id}` : null}
      />

      {/* Score + Cost */}
      <div style={{ display: "flex", gap: 12, marginBottom: 16, flexWrap: "wrap" }}>
        <ScoreBadge score={score} label="Quality" />
        <BudgetBadge costUsd={costUsd} budgetSuppressionActive={version.cost_estimate?.budget_suppression_active} />
        <span style={{ fontSize: 12, color: "#64748b" }}>
          Mode: <b style={{ color: "#94a3b8" }}>{version.execution_mode || "—"}</b>
        </span>
      </div>

      {/* Score improvement */}
      {version.optimization_data?.improvement != null && (
        <div style={infoBoxStyle}>
          📈 Score improved by <b>{version.optimization_data.improvement} points</b> over{" "}
          <b>{version.optimization_data.total_iterations}</b> iterations
        </div>
      )}

      {/* Diff View */}
      <SectionHeader>Before → After (Prompt Transformation)</SectionHeader>
      <div style={{ background: "#0f172a", borderRadius: 8, padding: 12, marginBottom: 16, overflow: "auto", maxHeight: 300 }}>
        <DiffView original={originalPrompt} refined={refinedPrompt} />
      </div>

      {/* Optimization Steps */}
      {optSteps.length > 0 && (
        <>
          <SectionHeader>Optimization Pipeline</SectionHeader>
          <div style={{ marginBottom: 16 }}>
            <OptimizationTimeline steps={optSteps} />
          </div>
        </>
      )}

      {/* Compliance Report */}
      {version.compliance_report && (
        <>
          <SectionHeader>Compliance Report</SectionHeader>
          <div style={{ background: "#0f172a", borderRadius: 8, padding: 12, marginBottom: 16, fontSize: 12 }}>
            {version.compliance_report.issues?.length > 0 ? (
              <ul style={{ margin: 0, paddingLeft: 16 }}>
                {version.compliance_report.issues.map((issue, i) => (
                  <li key={i} style={{ color: "#fbbf24", marginBottom: 2 }}>{issue}</li>
                ))}
              </ul>
            ) : (
              <span style={{ color: "#22c55e" }}>✓ No compliance issues detected</span>
            )}
          </div>
        </>
      )}

      {/* Feedback */}
      <SectionHeader>Your Feedback</SectionHeader>
      <div style={{ marginBottom: 16 }}>
        <ThumbsFeedback versionId={version.version_id || version.id} />
      </div>

      {/* Replay Button */}
      <button
        onClick={() => onReplay(version)}
        disabled={replayState.loading}
        style={{
          ...replayBtnStyle,
          width: "100%",
          padding: "10px 0",
          fontSize: 14,
          marginTop: 8,
          opacity: replayState.loading ? 0.6 : 1,
        }}
      >
        {replayState.loading ? "⏳ Replaying…" : "↺ Replay This Request"}
      </button>
      {replayState.error && (
        <div style={{ color: "#ef4444", marginTop: 8, fontSize: 12 }}>⚠ {replayState.error}</div>
      )}
      {replayState.success && (
        <div style={{ color: "#22c55e", marginTop: 8, fontSize: 12 }}>
          ✓ Replay complete. New version ID: <code>{replayState.newVersionId?.slice(0, 12)}</code>
        </div>
      )}
    </div>
  );
}

function SectionHeader({ children }) {
  return <div style={{ fontWeight: 700, fontSize: 12, color: "#64748b", textTransform: "uppercase", letterSpacing: 1, marginBottom: 6 }}>{children}</div>;
}

// ---------------------------------------------------------------------------
// Main: GovernanceDashboard
// ---------------------------------------------------------------------------
export default function GovernanceDashboard() {
  const [versions, setVersions]           = useState([]);
  const [total, setTotal]                 = useState(0);
  const [page, setPage]                   = useState(1);
  const [loading, setLoading]             = useState(false);
  const [fetchError, setFetchError]       = useState(null);
  const [retryCount, setRetryCount]       = useState(0);
  const [selectedVersion, setSelected]    = useState(null);
  const [replayState, setReplayState]     = useState({ loading: false, error: null, success: false, newVersionId: null });
  const [filterMode, setFilterMode]       = useState("all");
  const [searchQuery, setSearchQuery]     = useState("");
  const [activeTab, setActiveTab]         = useState("history"); // history | cost | safety
  const [systemState, setSystemState]     = useState(null);

  // ── Fetch history ───────────────────────────────────────────────────────
  const fetchVersions = useCallback(async () => {
    setLoading(true);
    setFetchError(null);
    try {
      const params = new URLSearchParams({
        page,
        page_size: PAGE_SIZE,
        ...(filterMode !== "all" ? { mode: filterMode } : {}),
        ...(searchQuery ? { q: searchQuery } : {}),
      });
      const res = await fetch(`${API_BASE}/api/v1/versions?${params}`, {
        headers: authHeaders(),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setVersions(data.versions || data.items || data || []);
      setTotal(data.total || 0);
    } catch (err) {
      setFetchError(err.message || "Failed to load history");
    } finally {
      setLoading(false);
    }
  }, [page, filterMode, searchQuery, retryCount]);

  const fetchSystemState = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/governance/system-state`, {
        headers: authHeaders(),
      });
      if (res.ok) {
        const data = await res.json();
        setSystemState(data);
      }
    } catch (err) {
      console.warn("Could not fetch system state:", err);
    }
  }, []);

  const toggleCircuit = useCallback(async (provider, action) => {
    try {
      const res = await fetch(`${API_BASE}/api/governance/system/circuit_override`, {
        method: "POST",
        headers: {
          ...authHeaders(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ provider, action })
      });
      if (res.ok) {
        fetchSystemState();
      }
    } catch (err) {
      console.error("Failed to toggle circuit:", err);
    }
  }, [fetchSystemState]);

  useEffect(() => { 
    fetchVersions(); 
    fetchSystemState();
  }, [fetchVersions, fetchSystemState]);

  // ── Replay ──────────────────────────────────────────────────────────────
  const handleReplay = useCallback(async (version) => {
    setReplayState({ loading: true, error: null, success: false, newVersionId: null });
    try {
      const res = await fetch(`${API_BASE}/api/v1/versions/${version.version_id || version.id}/replay`, {
        method: "POST",
        headers: {
          ...authHeaders(),
          "Content-Type": "application/json",
        },
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setReplayState({
        loading: false,
        error: null,
        success: true,
        newVersionId: data.version_id || null,
      });
      // Refresh list to show new version
      setTimeout(() => { setPage(1); setRetryCount((c) => c + 1); fetchSystemState(); }, 800);
    } catch (err) {
      setReplayState({ loading: false, error: err.message, success: false, newVersionId: null });
    }
  }, [fetchSystemState]);

  // ── Filter + search ─────────────────────────────────────────────────────
  const filteredVersions = useMemo(() => {
    if (!searchQuery) return versions;
    const q = searchQuery.toLowerCase();
    return versions.filter(
      (v) =>
        (v.prompt_text || v.best_prompt || "").toLowerCase().includes(q) ||
        (v.version_id || v.id || "").toLowerCase().includes(q)
    );
  }, [versions, searchQuery]);

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  // ── Render ──────────────────────────────────────────────────────────────
  return (
    <div style={containerStyle}>
      {/* Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 20 }}>
        <div>
          <h2 style={{ margin: 0, color: "#f1f5f9", fontSize: 22 }}>⚙ Governance Dashboard</h2>
          <p style={{ margin: "4px 0 0", color: "#64748b", fontSize: 13 }}>
            Prompt history, replay, diff view, and cost analytics
          </p>
          {systemState && (
            <div style={{ marginTop: 12, display: "flex", gap: 12, alignItems: "center" }}>
              <span style={{
                background: systemState.mode === "NORMAL" ? "rgba(34,197,94,0.15)" : 
                            systemState.mode === "HIGH_LOAD" ? "rgba(245,158,11,0.15)" : "rgba(239,68,68,0.15)",
                color: systemState.mode === "NORMAL" ? "#4ade80" : 
                       systemState.mode === "HIGH_LOAD" ? "#fbbf24" : "#f87171",
                padding: "4px 8px", borderRadius: 4, fontSize: 12, fontWeight: "bold", border: "1px solid currentColor"
              }}>
                Mode: {systemState.mode}
              </span>
              <span style={{ fontSize: 12, color: "#94a3b8" }}>
                Active Providers: {systemState.active_providers?.length || 0}
                <div style={{ display: "flex", gap: 8, marginTop: 4 }}>
                  {Object.entries(systemState.providers || {}).map(([name, data]) => (
                    <span key={name} style={{
                      padding: "2px 6px", borderRadius: 4, background: data.circuit_tripped ? "rgba(239,68,68,0.2)" : "rgba(34,197,94,0.2)",
                      color: data.circuit_tripped ? "#f87171" : "#4ade80", fontSize: 11, border: "1px solid currentColor", display: "inline-flex", alignItems: "center", gap: 4
                    }}>
                      {name}: {data.circuit_tripped ? "Tripped" : "Healthy"} ({((data.success_rate || 0) * 100).toFixed(0)}%)
                      <button 
                        onClick={() => toggleCircuit(name, data.circuit_tripped ? "reset" : "trip")}
                        style={{ background: "transparent", border: "1px solid currentColor", borderRadius: 3, color: "inherit", cursor: "pointer", fontSize: 9, padding: "1px 4px" }}>
                        {data.circuit_tripped ? "Reset" : "Trip"}
                      </button>
                    </span>
                  ))}
                </div>
              </span>
              {systemState.cooldown_active && (
                <span style={{ color: "#fbbf24", fontSize: 12 }}>⏳ Cooldown Active</span>
              )}
            </div>
          )}
        </div>
        <button onClick={() => { setRetryCount((c) => c + 1); fetchSystemState(); }} style={refreshBtnStyle} title="Refresh">
          ↻ Refresh
        </button>
      </div>

      {/* Tabs */}
      <div style={{ display: "flex", gap: 0, marginBottom: 16, borderBottom: "1px solid #1e293b" }}>
        {["history", "cost", "safety"].map((tab) => (
          <button
            key={tab}
            onClick={() => setActiveTab(tab)}
            style={{
              padding: "8px 20px", cursor: "pointer", fontSize: 13, fontWeight: 600,
              background: "transparent", border: "none", color: activeTab === tab ? "#60a5fa" : "#64748b",
              borderBottom: activeTab === tab ? "2px solid #60a5fa" : "2px solid transparent",
              textTransform: "capitalize", transition: "all 0.15s",
            }}
          >
            {tab === "history" ? "📋 History" : tab === "cost" ? "💰 Cost Analytics" : "🛡 Safety Trend"}
          </button>
        ))}
      </div>

      {activeTab === "history" && <>
      {/* Filters */}
      <div style={{ display: "flex", gap: 10, marginBottom: 16, flexWrap: "wrap" }}>
        <input
          placeholder="Search by prompt or version ID…"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          style={inputStyle}
        />
        <select
          value={filterMode}
          onChange={(e) => setFilterMode(e.target.value)}
          style={{ ...inputStyle, width: "auto", paddingRight: 24 }}
        >
          <option value="all">All modes</option>
          <option value="fast">Fast</option>
          <option value="pro">Pro</option>
          <option value="architect">Architect</option>
        </select>
      </div>

      {/* Error + Retry */}
      {fetchError && (
        <div style={errorBoxStyle}>
          ⚠ {fetchError}
          <button
            onClick={() => setRetryCount((c) => c + 1)}
            style={{ marginLeft: 12, padding: "4px 12px", borderRadius: 6, border: "none", cursor: "pointer", background: "#ef4444", color: "#fff", fontSize: 12 }}
          >
            Retry
          </button>
        </div>
      )}

      {/* Layout */}
      <div style={{ display: "grid", gridTemplateColumns: selectedVersion ? "1fr 400px" : "1fr", gap: 16, alignItems: "start" }}>

        {/* Table */}
        <div>
          {loading ? (
            <LoadingState message="Loading prompt history…" />
          ) : filteredVersions.length === 0 ? (
            <EmptyState />
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table style={{ width: "100%", borderCollapse: "collapse" }}>
                <thead>
                  <tr>
                    {["Version ID", "Prompt", "Score", "Cost", "Age", ""].map((h) => (
                      <th key={h} style={thStyle}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {filteredVersions.map((v) => (
                    <VersionRow
                      key={v.version_id || v.id}
                      version={v}
                      onReplay={handleReplay}
                      onSelect={setSelected}
                      isSelected={selectedVersion?.version_id === v.version_id}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* Pagination */}
          {totalPages > 1 && (
            <div style={{ display: "flex", justifyContent: "center", gap: 8, marginTop: 16 }}>
              <button onClick={() => setPage((p) => Math.max(1, p - 1))} disabled={page === 1} style={pageBtnStyle}>
                ← Prev
              </button>
              <span style={{ color: "#94a3b8", fontSize: 13, alignSelf: "center" }}>
                Page {page} / {totalPages}
              </span>
              <button onClick={() => setPage((p) => Math.min(totalPages, p + 1))} disabled={page === totalPages} style={pageBtnStyle}>
                Next →
              </button>
            </div>
          )}
        </div>

        {/* Detail panel */}
        {selectedVersion && (
          <DetailPanel
            version={selectedVersion}
            onClose={() => setSelected(null)}
            onReplay={handleReplay}
            replayState={replayState}
          />
        )}
      </div>
      </>}


      {activeTab === "cost" && <CostAnalyticsTab />}
      {activeTab === "safety" && <SafetyTrendTab systemState={systemState} />}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Loading / Empty states
// ---------------------------------------------------------------------------
function LoadingState({ message }) {
  return (
    <div style={{ textAlign: "center", padding: 48, color: "#64748b" }}>
      <div style={{ fontSize: 32, marginBottom: 12, animation: "spin 1s linear infinite" }}>⏳</div>
      <p style={{ margin: 0 }}>{message}</p>
    </div>
  );
}

function EmptyState() {
  return (
    <div style={{ textAlign: "center", padding: 48, color: "#64748b" }}>
      <div style={{ fontSize: 48, marginBottom: 12 }}>📭</div>
      <p style={{ margin: 0, fontSize: 15 }}>No prompt history yet.</p>
      <p style={{ margin: "4px 0 0", fontSize: 13 }}>Run your first analysis to see versioned results here.</p>
    </div>
  );
}

// ---------------------------------------------------------------------------
// CostAnalyticsTab
// ---------------------------------------------------------------------------
function CostAnalyticsTab() {
  const [data, setData] = React.useState(null);
  const [loading, setLoading] = React.useState(true);

  React.useEffect(() => {
    (async () => {
      try {
        const res = await fetch(`${API_BASE}/api/v1/cost-analytics?days=30`, {
          headers: authHeaders(),
        });
        if (res.ok) setData(await res.json());
      } catch { /* swallow */ }
      setLoading(false);
    })();
  }, []);

  if (loading) return <LoadingState message="Loading cost analytics…" />;
  if (!data) return <div style={{ color: "#64748b", textAlign: "center", padding: 40 }}>No cost data available.</div>;

  const maxDayCost = Math.max(...Object.values(data.by_day || {}).map(d => d.cost), 0.001);

  return (
    <div>
      {/* Summary cards */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 12, marginBottom: 20 }}>
        <div style={cardStyle}><div style={{ fontSize: 24, fontWeight: 700, color: "#22c55e" }}>${data.total_cost_usd?.toFixed(4)}</div><div style={{ fontSize: 11, color: "#64748b" }}>Total Cost (30d)</div></div>
        <div style={cardStyle}><div style={{ fontSize: 24, fontWeight: 700, color: "#60a5fa" }}>{(data.total_tokens || 0).toLocaleString()}</div><div style={{ fontSize: 11, color: "#64748b" }}>Total Tokens</div></div>
        <div style={cardStyle}><div style={{ fontSize: 24, fontWeight: 700, color: "#a78bfa" }}>{data.total_versions || 0}</div><div style={{ fontSize: 11, color: "#64748b" }}>Prompt Versions</div></div>
      </div>

      {/* Cost by model */}
      <SectionHeader>Cost by Model</SectionHeader>
      <div style={{ marginBottom: 20 }}>
        {Object.entries(data.by_model || {}).map(([model, info]) => (
          <div key={model} style={{ display: "flex", justifyContent: "space-between", padding: "6px 0", borderBottom: "1px solid #1e293b", fontSize: 13 }}>
            <span style={{ color: "#e2e8f0" }}>{model}</span>
            <span style={{ color: "#94a3b8" }}>${info.cost?.toFixed(4)} · {info.tokens?.toLocaleString()} tokens · {info.count} runs</span>
          </div>
        ))}
      </div>

      {/* Daily cost bar chart */}
      <SectionHeader>Daily Cost Trend</SectionHeader>
      <div style={{ display: "flex", alignItems: "flex-end", gap: 2, height: 120, padding: "8px 0" }}>
        {Object.entries(data.by_day || {}).slice(-30).map(([day, info]) => (
          <div key={day} style={{ flex: 1, display: "flex", flexDirection: "column", alignItems: "center" }}>
            <div
              title={`${day}: $${info.cost?.toFixed(4)}`}
              style={{
                width: "100%", maxWidth: 24,
                height: `${Math.max(4, (info.cost / maxDayCost) * 100)}px`,
                background: "linear-gradient(180deg, #60a5fa, #3b82f6)",
                borderRadius: "3px 3px 0 0",
                transition: "height 0.3s",
              }}
            />
            <div style={{ fontSize: 8, color: "#475569", marginTop: 2, transform: "rotate(-45deg)", whiteSpace: "nowrap" }}>
              {day.slice(5)}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// SafetyTrendTab
// ---------------------------------------------------------------------------
function SafetyTrendTab({ systemState }) {
  const [data, setData] = React.useState(null);
  const [loading, setLoading] = React.useState(true);
  const [fbStats, setFbStats] = React.useState(null);

  React.useEffect(() => {
    (async () => {
      try {
        const [trendRes, fbRes] = await Promise.all([
          fetch(`${API_BASE}/api/v1/safety-trend?days=30`, {
            headers: authHeaders(),
          }),
          fetch(`${API_BASE}/api/v1/feedback/stats?days=30`, {
            headers: authHeaders(),
          }),
        ]);
        if (trendRes.ok) setData(await trendRes.json());
        if (fbRes.ok) setFbStats(await fbRes.json());
      } catch { /* swallow */ }
      setLoading(false);
    })();
  }, []);

  if (loading) return <LoadingState message="Loading safety trend…" />;
  if (!data?.trend?.length) return <div style={{ color: "#64748b", textAlign: "center", padding: 40 }}>No safety data yet.</div>;

  const maxRisk = Math.max(...data.trend.map(t => t.avg_risk), 0.01);

  return (
    <div>
      {/* Feedback summary */}
      {fbStats && (
        <div style={{ display: "flex", gap: 16, marginBottom: 20 }}>
          <div style={cardStyle}>
            <div style={{ fontSize: 24, fontWeight: 700, color: "#22c55e" }}>👍 {fbStats.totals?.up || 0}</div>
            <div style={{ fontSize: 11, color: "#64748b" }}>Positive Feedback</div>
          </div>
          <div style={cardStyle}>
            <div style={{ fontSize: 24, fontWeight: 700, color: "#ef4444" }}>👎 {fbStats.totals?.down || 0}</div>
            <div style={{ fontSize: 11, color: "#64748b" }}>Negative Feedback</div>
          </div>
          <div style={cardStyle}>
            <div style={{ fontSize: 24, fontWeight: 700, color: "#f59e0b" }}>
              {fbStats.totals?.up && fbStats.totals?.down
                ? ((fbStats.totals.up / (fbStats.totals.up + fbStats.totals.down)) * 100).toFixed(0) + "%"
                : "—"}
            </div>
            <div style={{ fontSize: 11, color: "#64748b" }}>Satisfaction Rate</div>
          </div>
        </div>
      )}

      {/* Drift Monitor Metrics */}
      <SectionHeader>Shadow Execution Drift Metrics</SectionHeader>
      <div style={{ marginBottom: 20 }}>
        <p style={{ color: "#94a3b8", fontSize: 13 }}>Metrics recorded by DriftMonitor running shadow execution.</p>
        {systemState?.drift_metrics && Object.keys(systemState.drift_metrics).length > 0 ? (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: 16, marginTop: 16 }}>
            {Object.entries(systemState.drift_metrics).map(([key, val]) => (
              <div key={key} style={{ background: "rgba(15, 23, 42, 0.4)", padding: 16, borderRadius: 8, border: "1px solid #1e293b" }}>
                <div style={{ fontSize: 13, color: "#94a3b8", textTransform: "capitalize" }}>{key.replace(/_/g, ' ')}</div>
                <div style={{ fontSize: 24, fontWeight: "bold", color: "#60a5fa", marginTop: 8 }}>
                  {typeof val === 'number' ? val.toFixed(3) : val}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div style={{ color: "#94a3b8", marginTop: 10, padding: 20, background: "rgba(15, 23, 42, 0.4)", borderRadius: 8, border: "1px solid #1e293b" }}>
            No drift metrics available. Shadow execution may not have generated data yet.
          </div>
        )}
      </div>

      {/* Risk trend chart */}
      <SectionHeader>Daily Safety Risk (avg)</SectionHeader>
      <div style={{ display: "flex", alignItems: "flex-end", gap: 2, height: 120, padding: "8px 0" }}>
        {data.trend.map((t) => {
          const barColor = t.avg_risk > 0.6 ? "#ef4444" : t.avg_risk > 0.3 ? "#f59e0b" : "#22c55e";
          return (
            <div key={t.date} style={{ flex: 1, display: "flex", flexDirection: "column", alignItems: "center" }}>
              <div
                title={`${t.date}: avg_risk=${t.avg_risk} max=${t.max_risk} count=${t.count} blocked=${t.blocked}`}
                style={{
                  width: "100%", maxWidth: 24,
                  height: `${Math.max(4, (t.avg_risk / maxRisk) * 100)}px`,
                  background: barColor,
                  borderRadius: "3px 3px 0 0",
                  transition: "height 0.3s",
                }}
              />
              {t.blocked > 0 && <div style={{ fontSize: 8, color: "#ef4444" }}>🚫</div>}
              <div style={{ fontSize: 8, color: "#475569", marginTop: 2, transform: "rotate(-45deg)", whiteSpace: "nowrap" }}>
                {t.date.slice(5)}
              </div>
            </div>
          );
        })}
      </div>

      {/* Table */}
      <SectionHeader style={{ marginTop: 20 }}>Daily Breakdown</SectionHeader>
      <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12, marginTop: 8 }}>
        <thead>
          <tr>
            {["Date", "Avg Risk", "Max Risk", "Scans", "Blocked"].map(h => (
              <th key={h} style={thStyle}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.trend.map((t) => (
            <tr key={t.date}>
              <td style={tdStyle}>{t.date}</td>
              <td style={{ ...tdStyle, color: t.avg_risk > 0.4 ? "#ef4444" : "#22c55e" }}>{t.avg_risk}</td>
              <td style={tdStyle}>{t.max_risk}</td>
              <td style={tdStyle}>{t.count}</td>
              <td style={{ ...tdStyle, color: t.blocked > 0 ? "#ef4444" : "#94a3b8" }}>{t.blocked}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const cardStyle = {
  background: "#1e293b", borderRadius: 10, padding: "16px 20px",
  border: "1px solid #334155", flex: 1, textAlign: "center",
};

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------
const containerStyle = {
  background: "#0f172a",
  borderRadius: 16,
  padding: 24,
  color: "#e2e8f0",
  fontFamily: "'Inter', 'Segoe UI', sans-serif",
  minHeight: 400,
};

const thStyle = {
  textAlign: "left",
  padding: "8px 12px",
  fontSize: 11,
  fontWeight: 700,
  color: "#64748b",
  textTransform: "uppercase",
  letterSpacing: 1,
  borderBottom: "1px solid #1e293b",
};

const tdStyle = {
  padding: "10px 12px",
  borderBottom: "1px solid #1e293b",
  verticalAlign: "middle",
};

const replayBtnStyle = {
  background: "rgba(96,165,250,0.15)",
  color: "#60a5fa",
  border: "1px solid #60a5fa",
  borderRadius: 6,
  padding: "4px 12px",
  cursor: "pointer",
  fontSize: 12,
  fontWeight: 600,
  transition: "background 0.15s",
};

const panelStyle = {
  background: "#1e293b",
  borderRadius: 12,
  padding: 20,
  border: "1px solid #334155",
  position: "sticky",
  top: 16,
  maxHeight: "80vh",
  overflowY: "auto",
};

const closeBtnStyle = {
  background: "transparent",
  border: "none",
  color: "#64748b",
  cursor: "pointer",
  fontSize: 18,
  lineHeight: 1,
};

const infoBoxStyle = {
  background: "rgba(96,165,250,0.08)",
  border: "1px solid rgba(96,165,250,0.25)",
  borderRadius: 8,
  padding: "8px 12px",
  fontSize: 13,
  color: "#93c5fd",
  marginBottom: 16,
};

const errorBoxStyle = {
  background: "rgba(239,68,68,0.08)",
  border: "1px solid rgba(239,68,68,0.3)",
  borderRadius: 8,
  padding: "10px 16px",
  fontSize: 13,
  color: "#fca5a5",
  marginBottom: 16,
  display: "flex",
  alignItems: "center",
};

const inputStyle = {
  flex: 1,
  minWidth: 220,
  background: "#1e293b",
  border: "1px solid #334155",
  borderRadius: 8,
  color: "#e2e8f0",
  padding: "8px 12px",
  fontSize: 13,
  outline: "none",
};

const pageBtnStyle = {
  background: "#1e293b",
  border: "1px solid #334155",
  color: "#94a3b8",
  borderRadius: 6,
  padding: "6px 14px",
  cursor: "pointer",
  fontSize: 13,
};

const refreshBtnStyle = {
  background: "rgba(96,165,250,0.12)",
  border: "1px solid rgba(96,165,250,0.3)",
  borderRadius: 8,
  color: "#60a5fa",
  padding: "8px 16px",
  cursor: "pointer",
  fontSize: 13,
  fontWeight: 600,
};
