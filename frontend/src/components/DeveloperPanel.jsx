/**
 * DeveloperPanel — expandable debug overlay for Developer Mode
 *
 * Shows:
 *   - Model info (provider, name, tier)
 *   - Token breakdown (input, output, total)
 *   - Cost (USD)
 *   - Routing decision + reason
 *   - Cache info (hit/miss, source)
 *   - Latency breakdown
 *   - Trace ID (copyable)
 *   - Redis health state
 *   - Copy raw JSON button
 */
import React, { useState } from 'react';

export default function DeveloperPanel({ debug = null, rawResult = null }) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);

  if (!debug) return null;

  const handleCopyRaw = () => {
    const raw = JSON.stringify({ debug, result: rawResult }, null, 2);
    navigator.clipboard.writeText(raw).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };

  const handleCopyTrace = () => {
    navigator.clipboard.writeText(debug.trace_id || '');
  };

  const redisHealthColor = {
    healthy: '#10b981',
    degraded: '#f59e0b',
    unavailable: '#ef4444',
  }[debug.redis_health?.toLowerCase()] || '#94a3b8';

  return (
    <div style={styles.container} id="developer-panel">
      {/* Toggle bar */}
      <button
        id="devpanel-toggle"
        style={styles.toggleBar}
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
      >
        <span style={styles.toggleIcon}>🛠️</span>
        <span style={styles.toggleLabel}>Developer Debug Panel</span>
        <div style={styles.quickPills}>
          <QuickPill color="#10b981" icon="🤖" label={debug.model_name || '—'} />
          <QuickPill color="#6366f1" icon="🪙" label={`${debug.total_tokens || 0} tok`} />
          <QuickPill color="#f59e0b" icon="⚡" label={`${(debug.latency_ms || 0).toFixed(0)}ms`} />
        </div>
        <span style={{ ...styles.chevron, transform: open ? 'rotate(180deg)' : 'rotate(0)' }}>▾</span>
      </button>

      {/* Panel body */}
      {open && (
        <div style={styles.panel} id="devpanel-body">

          {/* Row 1: Model */}
          <Section title="Model">
            <InfoRow label="Provider" value={debug.model_provider} />
            <InfoRow label="Model" value={debug.model_name} />
            <InfoRow label="Routing Tier" value={
              <Pill color={tierColor(debug.routing_tier)}>{debug.routing_tier}</Pill>
            } />
            <InfoRow label="Routing Reason" value={debug.routing_reason} mono />
          </Section>

          {/* Row 2: Tokens */}
          <Section title="Token Usage">
            <div style={styles.tokenBars}>
              <TokenBar label="Input" value={debug.input_tokens} total={debug.total_tokens} color="#6366f1" />
              <TokenBar label="Output" value={debug.output_tokens} total={debug.total_tokens} color="#8b5cf6" />
            </div>
            <InfoRow label="Total Tokens" value={debug.total_tokens} />
            <InfoRow label="Cost (USD)" value={`$${(debug.cost_usd || 0).toFixed(6)}`} />
          </Section>

          {/* Row 3: Cache */}
          <Section title="Cache">
            <InfoRow label="Cache Hit" value={
              <Pill color={debug.cache_hit ? '#10b981' : '#64748b'}>
                {debug.cache_hit ? '✓ HIT' : '✗ MISS'}
              </Pill>
            } />
            <InfoRow label="Source" value={debug.cache_source || '—'} />
            <InfoRow label="Rate-Limit Shard" value={`#${debug.rate_limit_shard ?? '—'}`} />
          </Section>

          {/* Row 4: Performance */}
          <Section title="Performance">
            <InfoRow label="Total Latency" value={`${(debug.latency_ms || 0).toFixed(1)}ms`} />
            <InfoRow label="Mode Selected" value={debug.mode_selected} />
            <InfoRow label="Mode Effective" value={debug.mode_effective} />
          </Section>

          {/* Row 5: Infrastructure */}
          <Section title="Infrastructure">
            <InfoRow label="Redis Health" value={
              <Pill color={redisHealthColor}>{debug.redis_health}</Pill>
            } />
            <InfoRow label="Trace ID" value={
              <span style={styles.traceRow}>
                <code style={styles.traceCode}>{debug.trace_id || '—'}</code>
                <button style={styles.copySmall} onClick={handleCopyTrace} title="Copy trace ID">⎘</button>
              </span>
            } />
          </Section>

          {/* Copy raw JSON */}
          <button
            id="devpanel-copy-raw"
            style={{ ...styles.copyBtn, ...(copied ? styles.copyBtnSuccess : {}) }}
            onClick={handleCopyRaw}
          >
            {copied ? '✓ Copied!' : '⎘ Copy Raw JSON'}
          </button>
        </div>
      )}
    </div>
  );
}

// ── Sub-components ────────────────────────────────────────────

function Section({ title, children }) {
  return (
    <div style={styles.section}>
      <p style={styles.sectionTitle}>{title}</p>
      <div style={styles.infoGrid}>{children}</div>
    </div>
  );
}

function InfoRow({ label, value, mono = false }) {
  return (
    <div style={styles.infoRow}>
      <span style={styles.infoLabel}>{label}</span>
      <span style={{ ...styles.infoValue, ...(mono ? styles.monoFont : {}) }}>
        {value ?? '—'}
      </span>
    </div>
  );
}

function Pill({ color, children }) {
  return (
    <span style={{
      padding: '2px 8px', borderRadius: '99px', fontSize: '12px',
      fontWeight: 700, background: `${color}22`, color, border: `1px solid ${color}55`,
    }}>
      {children}
    </span>
  );
}

function QuickPill({ color, icon, label }) {
  return (
    <span style={{
      padding: '3px 8px', borderRadius: '6px',
      background: `${color}15`, color, fontSize: '11px', fontWeight: 600,
      border: `1px solid ${color}30`,
    }}>
      {icon} {label}
    </span>
  );
}

function TokenBar({ label, value, total, color }) {
  const pct = total > 0 ? Math.round((value / total) * 100) : 0;
  return (
    <div style={styles.tokenBarContainer}>
      <div style={styles.tokenBarHeader}>
        <span style={styles.tokenBarLabel}>{label}</span>
        <span style={{ color, fontSize: '12px', fontWeight: 700 }}>{value} ({pct}%)</span>
      </div>
      <div style={styles.tokenBarTrack}>
        <div style={{ ...styles.tokenBarFill, width: `${pct}%`, background: color }} />
      </div>
    </div>
  );
}

function tierColor(tier) {
  return { cheap: '#10b981', mid: '#6366f1', high: '#8b5cf6' }[tier] || '#94a3b8';
}

// ── Styles ────────────────────────────────────────────────────

const styles = {
  container: {
    borderRadius: '12px',
    border: '1px solid rgba(16,185,129,0.2)',
    overflow: 'hidden',
    fontFamily: 'Inter, system-ui, sans-serif',
  },
  toggleBar: {
    width: '100%', display: 'flex', alignItems: 'center', gap: '10px',
    padding: '12px 16px',
    background: 'rgba(16,185,129,0.06)',
    border: 'none', cursor: 'pointer', color: '#6ee7b7',
    fontSize: '14px', fontWeight: 600, textAlign: 'left',
  },
  toggleIcon: { fontSize: '16px' },
  toggleLabel: { flexGrow: 1 },
  quickPills: { display: 'flex', gap: '6px', flexWrap: 'wrap' },
  chevron: { transition: 'transform 0.2s', opacity: 0.6, fontSize: '12px' },
  panel: {
    padding: '16px', background: '#0f172a',
    display: 'flex', flexDirection: 'column', gap: '16px',
  },
  section: {
    background: 'rgba(255,255,255,0.03)',
    border: '1px solid rgba(255,255,255,0.07)',
    borderRadius: '8px', padding: '14px',
  },
  sectionTitle: {
    margin: '0 0 10px', fontSize: '11px', fontWeight: 700,
    color: '#64748b', textTransform: 'uppercase', letterSpacing: '0.08em',
  },
  infoGrid: { display: 'flex', flexDirection: 'column', gap: '6px' },
  infoRow: {
    display: 'flex', gap: '12px', alignItems: 'flex-start',
    justifyContent: 'space-between', fontSize: '13px',
  },
  infoLabel: { color: '#64748b', flexShrink: 0, minWidth: '120px' },
  infoValue: { color: '#e2e8f0', textAlign: 'right', wordBreak: 'break-all' },
  monoFont: { fontFamily: 'monospace', fontSize: '12px', color: '#94a3b8' },
  tokenBarContainer: { display: 'flex', flexDirection: 'column', gap: '4px', marginBottom: '8px' },
  tokenBarHeader: { display: 'flex', justifyContent: 'space-between', fontSize: '12px', color: '#94a3b8' },
  tokenBarLabel: { fontWeight: 600 },
  tokenBarTrack: { height: '6px', background: 'rgba(255,255,255,0.08)', borderRadius: '99px', overflow: 'hidden' },
  tokenBarFill: { height: '100%', borderRadius: '99px', transition: 'width 0.6s ease' },
  traceRow: { display: 'flex', alignItems: 'center', gap: '6px', maxWidth: '280px' },
  traceCode: {
    fontFamily: 'monospace', fontSize: '11px', color: '#94a3b8',
    background: 'rgba(255,255,255,0.05)', padding: '2px 6px',
    borderRadius: '4px', wordBreak: 'break-all',
  },
  copySmall: {
    background: 'none', border: '1px solid rgba(255,255,255,0.1)',
    borderRadius: '4px', padding: '2px 6px', cursor: 'pointer',
    color: '#64748b', fontSize: '14px',
  },
  copyBtn: {
    padding: '10px 20px', borderRadius: '8px', fontSize: '13px', fontWeight: 600,
    background: 'rgba(16,185,129,0.1)',
    border: '1px solid rgba(16,185,129,0.3)',
    color: '#6ee7b7', cursor: 'pointer', width: '100%',
    transition: 'all 0.2s',
  },
  copyBtnSuccess: {
    background: 'rgba(16,185,129,0.25)',
    border: '1px solid rgba(16,185,129,0.6)',
    color: '#34d399',
  },
};
