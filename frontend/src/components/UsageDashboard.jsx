import React, { useCallback, useEffect, useState } from 'react';
import { authHeaders } from '../lib/authToken';

const BASE_URL = import.meta.env?.VITE_API_URL || 'http://localhost:8000';

const PLAN_COLORS = {
  free:       { accent: '#64748b', badge: '#1e293b', label: 'Free' },
  starter:    { accent: '#10b981', badge: '#064e3b', label: 'Starter' },
  pro:        { accent: '#8b5cf6', badge: '#4c1d95', label: 'Pro' },
  team:       { accent: '#06b6d4', badge: '#164e63', label: 'Team' },
  pro_plus:   { accent: '#06b6d4', badge: '#164e63', label: 'Team' },
  business:   { accent: '#f59e0b', badge: '#78350f', label: 'Business' },
  enterprise: { accent: '#ef4444', badge: '#450a0a', label: 'Enterprise' },
};

const UPGRADE_LABELS = {
  starter:    'Starter (₹99/mo)',
  pro:        'Pro (₹599/mo)',
  team:       'Team (₹1,999/mo)',
  business:   'Business (₹4,999/mo)',
  enterprise: 'Enterprise (₹9,999/mo)',
};

async function fetchWithAuth(path) {
  const headers = authHeaders();
  if (!headers.Authorization) return null;
  const res = await fetch(`${BASE_URL}${path}`, { headers });
  if (!res.ok) return null;
  return res.json();
}

export default function UsageDashboard({ onUpgradeClick }) {
  const [usage, setUsage] = useState(null);
  const [plan, setPlan] = useState(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const [u, p] = await Promise.all([
        fetchWithAuth('/v1/usage'),
        fetchWithAuth('/plan'),
      ]);
      setUsage(u);
      setPlan(p);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  if (loading) return <div style={s.skeleton} id="usage-loading">Loading usage...</div>;
  if (!usage || !plan) return null;

  const colors = PLAN_COLORS[usage.plan] || PLAN_COLORS.free;
  const upgradeLabel = UPGRADE_LABELS[plan.upgrade_to] || 'next plan';
  const detail = usage.usage || {};
  
  const creditsDisplay = usage.plan === 'free' 
    ? 'BYOK' 
    : `${Math.round(usage.credits_remaining)} / ${usage.monthly_limit}`;
  const savingsDisplay = `$${(usage.savings_usd || 0).toFixed(2)}`;
  const rateLimit = plan.limits?.rate_limit_per_minute ?? 0;

  return (
    <div style={{ ...s.container, borderColor: `${colors.accent}55` }} id="usage-dashboard">
      <div style={s.header}>
        <span style={{ ...s.planBadge, background: colors.badge, color: colors.accent }}>
          {colors.label}
        </span>
        <span style={s.headerTitle}>Monthly Usage</span>
        <button style={s.refreshBtn} onClick={refresh} title="Refresh usage" id="usage-refresh-btn">Refresh</button>
      </div>

      <div style={s.limitGrid}>
        <Metric label="Credits Left" value={creditsDisplay} />
        <Metric label="Est. Savings" value={savingsDisplay} />
        <Metric label="Reqs / min" value={rateLimit} />
      </div>

      <QuotaBar id="usage-messages" label="Messages" quota={detail.messages} color="#6366f1" always />
      <QuotaBar id="usage-reasoning" label="Deep Reasoning" quota={detail.reasoning} color="#8b5cf6" lockLabel="Pro" />
      <QuotaBar id="usage-agent" label="Agent Runs" quota={detail.agent} color="#06b6d4" lockLabel="Pro" />
      <QuotaBar id="usage-developer" label="Dev Prompts" quota={detail.developer} color="#10b981" lockLabel="Pro" />

      <div style={s.tokenRow}>
        <span>Tokens this month</span>
        <span style={s.tokenValue}>{detail.tokens?.total ?? 0}</span>
      </div>

      {plan.upgrade_available && (
        <button id="usage-upgrade-btn" style={s.upgradeBtn} onClick={onUpgradeClick}>
          Upgrade to {upgradeLabel}
        </button>
      )}
    </div>
  );
}

function Metric({ label, value }) {
  return (
    <div style={s.metricBox}>
      <div style={s.metricLabel}>{label}</div>
      <div style={s.metricValue}>{value}</div>
    </div>
  );
}

function QuotaBar({ id, label, quota, color, lockLabel = 'Starter', always = false }) {
  if (!always && !quota?.available) {
    return (
      <div style={s.barContainer} id={id}>
        <div style={s.barLabelRow}>
          <span>{label}</span>
          <span style={s.lockBadge}>{lockLabel}</span>
        </div>
        <div style={s.barTrack}>
          <div style={{ ...s.barFill, width: '0%', background: '#334155' }} />
        </div>
      </div>
    );
  }

  const pct = Math.min(100, quota?.pct || 0);
  const atLimit = quota?.at_limit;
  const barColor = atLimit ? '#ef4444' : pct > 80 ? '#f59e0b' : color;

  return (
    <div style={s.barContainer} id={id}>
      <div style={s.barLabelRow}>
        <span style={s.barLabel}>{label}</span>
        <span style={{ ...s.barCount, color: atLimit ? '#ef4444' : '#94a3b8' }}>
          {quota?.used ?? 0} / {quota?.limit ?? 0}
          {atLimit && <span style={s.limitTag}> LIMIT</span>}
        </span>
      </div>
      <div style={s.barTrack}>
        <div
          style={{
            ...s.barFill,
            width: `${pct}%`,
            background: barColor,
            boxShadow: atLimit ? `0 0 8px ${barColor}66` : 'none',
          }}
        />
      </div>
      <div style={s.barRemaining}>
        {quota?.remaining > 0
          ? <span>{quota.remaining} remaining</span>
          : <span style={{ color: '#ef4444' }}>Quota exhausted</span>
        }
      </div>
    </div>
  );
}

const s = {
  container: {
    background: '#0f172a',
    border: '1px solid',
    borderRadius: '8px',
    padding: '18px',
    display: 'flex',
    flexDirection: 'column',
    gap: '14px',
    fontFamily: 'Inter, system-ui, sans-serif',
  },
  skeleton: {
    padding: '20px',
    color: '#64748b',
    fontSize: '13px',
    background: '#0f172a',
    borderRadius: '8px',
  },
  header: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
  },
  planBadge: {
    padding: '4px 10px',
    borderRadius: '8px',
    fontSize: '12px',
    fontWeight: 700,
    letterSpacing: '0.06em',
    textTransform: 'uppercase',
  },
  headerTitle: {
    flexGrow: 1,
    color: '#94a3b8',
    fontSize: '13px',
    fontWeight: 600,
  },
  refreshBtn: {
    background: 'transparent',
    border: '1px solid rgba(100,116,139,0.35)',
    borderRadius: '8px',
    color: '#94a3b8',
    cursor: 'pointer',
    fontSize: '12px',
    padding: '5px 8px',
  },
  limitGrid: {
    display: 'grid',
    gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
    gap: '8px',
  },
  metricBox: {
    border: '1px solid rgba(100,116,139,0.25)',
    borderRadius: '8px',
    padding: '9px',
  },
  metricLabel: {
    color: '#64748b',
    fontSize: '11px',
  },
  metricValue: {
    color: '#e2e8f0',
    fontSize: '16px',
    fontWeight: 800,
    marginTop: '2px',
  },
  barContainer: {
    display: 'flex',
    flexDirection: 'column',
    gap: '5px',
  },
  barLabelRow: {
    display: 'flex',
    justifyContent: 'space-between',
    gap: '10px',
    fontSize: '13px',
    color: '#cbd5e1',
  },
  barLabel: { fontWeight: 500 },
  barCount: { fontSize: '12px' },
  limitTag: {
    fontSize: '10px',
    fontWeight: 700,
    letterSpacing: '0.06em',
    marginLeft: '4px',
  },
  barTrack: {
    height: '7px',
    background: 'rgba(255,255,255,0.07)',
    borderRadius: '8px',
    overflow: 'hidden',
  },
  barFill: {
    height: '100%',
    borderRadius: '8px',
    transition: 'width 0.5s ease, background 0.3s',
  },
  barRemaining: { fontSize: '11px', color: '#64748b' },
  lockBadge: {
    padding: '2px 8px',
    borderRadius: '8px',
    fontSize: '10px',
    fontWeight: 700,
    background: 'rgba(100,116,139,0.2)',
    color: '#94a3b8',
    border: '1px solid rgba(100,116,139,0.3)',
  },
  tokenRow: {
    display: 'flex',
    justifyContent: 'space-between',
    fontSize: '12px',
    color: '#64748b',
    borderTop: '1px solid rgba(255,255,255,0.06)',
    paddingTop: '10px',
  },
  tokenValue: { color: '#94a3b8', fontFamily: 'monospace' },
  upgradeBtn: {
    width: '100%',
    padding: '11px',
    background: '#6366f1',
    border: 'none',
    borderRadius: '8px',
    color: '#fff',
    fontSize: '14px',
    fontWeight: 700,
    cursor: 'pointer',
  },
};
