import { useState, useEffect } from "react";
import { getStats, resetAnalytics } from "../content/analytics";

function StatCard({ icon, label, value, sub, color = "#6366f1" }) {
  return (
    <div className="pp-stat-card">
      <div className="pp-stat-card-icon" style={{ background: `${color}1a`, color }} aria-hidden="true">{icon}</div>
      <div className="pp-stat-card-body">
        <div className="pp-stat-card-value" style={{ color }}>{value}</div>
        <div className="pp-stat-card-label">{label}</div>
        {sub && <div className="pp-stat-card-sub">{sub}</div>}
      </div>
    </div>
  );
}

function Sparkline({ data = [] }) {
  if (!data.length) return null;
  const max = Math.max(...data.map(d => d.count), 1);
  return (
    <div className="pp-sparkline" role="img" aria-label="7-day activity chart">
      {data.map((d, i) => (
        <div key={i} className="pp-spark-col">
          <div
            className="pp-spark-bar"
            style={{ height: `${Math.max(4, Math.round((d.count / max) * 40))}px` }}
            title={`${d.label}: ${d.count} optimizations`}
          />
          <div className="pp-spark-label">{d.label.slice(0, 1)}</div>
        </div>
      ))}
    </div>
  );
}

function ScoreTrend({ trend = [] }) {
  if (trend.length < 2) return null;
  const w = 200; const h = 40;
  const max = Math.max(...trend, 100);
  const min = Math.min(...trend, 0);
  const range = max - min || 1;
  const pts = trend.map((v, i) => {
    const x = (i / (trend.length - 1)) * w;
    const y = h - ((v - min) / range) * h;
    return `${x},${y}`;
  }).join(" ");
  return (
    <svg className="pp-score-trend-svg" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-hidden="true">
      <polyline points={pts} fill="none" stroke="#6366f1" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

const PRESET_LABELS = {
  auto: "Auto", professional: "Professional", shorter: "Shorter", longer: "Longer",
  creative: "Creative", coding: "Coding", academic: "Academic", business: "Business",
  marketing: "Marketing", seo: "SEO", email: "Email", interview: "Interview", explain: "Explain",
};

export default function AnalyticsPanel() {
  const [stats, setStats] = useState(null);
  const [loading, setLoading] = useState(true);
  const [confirming, setConfirming] = useState(false);

  const load = async () => {
    setLoading(true);
    try { setStats(await getStats()); } finally { setLoading(false); }
  };

  useEffect(() => { load(); }, []);

  const onReset = async () => {
    if (!confirming) { setConfirming(true); return; }
    await resetAnalytics();
    setConfirming(false);
    load();
  };

  if (loading) return <div className="pp-panel pp-empty pp-thinking">Loading</div>;

  if (!stats || stats.totalOptimizations === 0) {
    return (
      <div className="pp-panel">
        <div className="pp-empty">
          <div className="pp-empty-icon">📊</div>
          <div>No analytics data yet</div>
          <div className="pp-empty-hint">Start optimizing prompts and your stats will appear here</div>
        </div>
      </div>
    );
  }

  return (
    <div className="pp-panel" role="tabpanel" aria-label="Analytics">
      {/* Primary stats grid */}
      <div className="pp-stat-grid">
        <StatCard icon="⚡" label="Optimizations" value={stats.totalOptimizations} color="#6366f1" />
        <StatCard icon="✅" label="Acceptance rate" value={`${stats.acceptanceRate}%`} sub={`${stats.acceptedSuggestions} accepted`} color="#10b981" />
        <StatCard icon="🏅" label="Avg prompt score" value={stats.avgScore || "–"} color="#f59e0b" />
        <StatCard icon="💰" label="Est. savings" value={stats.savingsFormatted} sub="vs. GPT-4o" color="#34d399" />
      </div>

      {/* 7-day sparkline */}
      <div className="pp-insight-card">
        <div className="pp-insight-card-title">7-Day Activity</div>
        <Sparkline data={stats.sparkline} />
        <div className="pp-insight-card-footer">
          Total this week: {stats.sparkline.reduce((s, d) => s + d.count, 0)} optimizations
        </div>
      </div>

      {/* Score trend */}
      {stats.scoreTrend.length >= 2 && (
        <div className="pp-insight-card">
          <div className="pp-insight-card-title">Score Trend (last {stats.scoreTrend.length} prompts)</div>
          <ScoreTrend trend={stats.scoreTrend} />
          <div className="pp-insight-card-footer">
            Current avg: <strong style={{ color: "#6366f1" }}>{stats.avgScore}</strong>
          </div>
        </div>
      )}

      {/* Top preset */}
      <div className="pp-insight-card">
        <div className="pp-insight-card-title">Most Used Preset</div>
        <div className="pp-top-preset">
          <span className="pp-chip pp-chip--accent">{PRESET_LABELS[stats.topPreset] || stats.topPreset}</span>
          <span className="pp-insight-card-footer" style={{ marginTop: 0 }}>{stats.topPresetCount} uses</span>
        </div>
      </div>

      {/* Session info */}
      <div className="pp-insight-card">
        <div className="pp-insight-row">
          <span className="pp-insight-key">Total sessions</span>
          <span className="pp-insight-val">{stats.sessionCount}</span>
        </div>
        <div className="pp-insight-row">
          <span className="pp-insight-key">Tokens analyzed</span>
          <span className="pp-insight-val">{stats.totalTokensProcessed.toLocaleString()}</span>
        </div>
        <div className="pp-insight-row">
          <span className="pp-insight-key">Last active</span>
          <span className="pp-insight-val">{stats.lastActiveDate || "–"}</span>
        </div>
      </div>

      {/* Reset */}
      <button
        className={`pp-tpl-btn ${confirming ? "pp-tpl-btn--danger" : ""}`}
        style={{ width: "100%", marginTop: 4 }}
        onClick={onReset}
        aria-label={confirming ? "Confirm reset analytics" : "Reset all analytics data"}
      >
        {confirming ? "⚠️ Click again to confirm reset" : "Reset Analytics"}
      </button>
      {confirming && (
        <button className="pp-tpl-btn" style={{ width: "100%", marginTop: 4 }} onClick={() => setConfirming(false)}>
          Cancel
        </button>
      )}
    </div>
  );
}
