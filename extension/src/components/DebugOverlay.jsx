/**
 * Extension: DebugOverlay — developer mode overlay injected in the popup
 *
 * Shows debug metadata inline in the extension, with:
 *   - Model + tier badge
 *   - Token counts
 *   - Cost (USD)
 *   - Trace ID (copyable)
 *   - Copy raw JSON button
 */
import React, { useState } from 'react';

export default function DebugOverlay({ debug = null, rawResponse = null }) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);

  if (!debug) return null;

  const copyRaw = () => {
    navigator.clipboard.writeText(JSON.stringify(rawResponse || debug, null, 2)).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };

  const copyTrace = () => {
    navigator.clipboard.writeText(debug.trace_id || '');
  };

  const redisColor = { healthy: '#10b981', degraded: '#f59e0b', unavailable: '#ef4444' }[debug.redis_health] || '#64748b';
  const tierColor = { cheap: '#10b981', mid: '#6366f1', high: '#8b5cf6' }[debug.routing_tier] || '#64748b';

  return (
    <div style={s.container} id="ext-debug-overlay">
      <button style={s.toggleBtn} id="ext-debug-toggle" onClick={() => setOpen((o) => !o)}>
        <span>🛠️ Debug</span>
        <span style={s.inlineBadge}>{debug.model_name || '—'}</span>
        <span style={s.inlineBadge}>{debug.total_tokens || 0} tok</span>
        <span style={{ ...s.chevron, transform: open ? 'rotate(180deg)' : 'rotate(0)' }}>▾</span>
      </button>

      {open && (
        <div style={s.body} id="ext-debug-body">

          {/* Row: Model */}
          <Row label="Model" value={<Pill color={tierColor}>{debug.routing_tier?.toUpperCase()} · {debug.model_name}</Pill>} />

          {/* Row: Tokens */}
          <Row label="Tokens" value={
            <span style={s.tokens}>
              <span style={{ color: '#818cf8' }}>↑{debug.input_tokens}</span>
              &nbsp;+&nbsp;
              <span style={{ color: '#a78bfa' }}>↓{debug.output_tokens}</span>
              &nbsp;=&nbsp;{debug.total_tokens}
            </span>
          } />

          {/* Row: Cost */}
          <Row label="Cost" value={`$${(debug.cost_usd || 0).toFixed(6)}`} />

          {/* Row: Latency */}
          <Row label="Latency" value={`${(debug.latency_ms || 0).toFixed(0)}ms`} />

          {/* Row: Cache */}
          <Row label="Cache" value={
            <Pill color={debug.cache_hit ? '#10b981' : '#64748b'}>
              {debug.cache_hit ? `✓ ${debug.cache_source}` : '✗ miss'}
            </Pill>
          } />

          {/* Row: Redis */}
          <Row label="Redis" value={<Pill color={redisColor}>{debug.redis_health}</Pill>} />

          {/* Row: Trace ID */}
          <div style={s.traceRow}>
            <span style={s.traceLabel}>Trace</span>
            <code style={s.traceCode} id="ext-trace-id">{(debug.trace_id || '').slice(0, 18)}…</code>
            <button style={s.miniBtn} id="ext-copy-trace" onClick={copyTrace} title="Copy trace ID">⎘</button>
          </div>

          {/* Copy raw */}
          <button
            id="ext-copy-raw"
            style={{ ...s.copyBtn, ...(copied ? s.copyBtnOk : {}) }}
            onClick={copyRaw}
          >
            {copied ? '✓ Copied!' : '⎘ Copy Raw JSON'}
          </button>
        </div>
      )}
    </div>
  );
}

function Row({ label, value }) {
  return (
    <div style={s.row}>
      <span style={s.rowLabel}>{label}</span>
      <span style={s.rowValue}>{value}</span>
    </div>
  );
}

function Pill({ color, children }) {
  return (
    <span style={{ ...s.pill, background: `${color}22`, border: `1px solid ${color}55`, color }}>
      {children}
    </span>
  );
}

const s = {
  container: {
    borderRadius: '10px', border: '1px solid rgba(16,185,129,0.2)',
    overflow: 'hidden', marginTop: '10px',
    fontFamily: 'Inter, system-ui, sans-serif',
  },
  toggleBtn: {
    width: '100%', display: 'flex', alignItems: 'center', gap: '6px',
    padding: '8px 12px', background: 'rgba(16,185,129,0.07)',
    border: 'none', cursor: 'pointer', color: '#6ee7b7',
    fontSize: '12px', fontWeight: 600, textAlign: 'left',
  },
  inlineBadge: {
    padding: '2px 6px', borderRadius: '6px',
    background: 'rgba(255,255,255,0.07)', color: '#94a3b8',
    fontSize: '11px', marginLeft: '2px',
  },
  chevron: { marginLeft: 'auto', opacity: 0.6, transition: 'transform 0.2s' },
  body: {
    padding: '10px 12px', background: '#0f172a',
    display: 'flex', flexDirection: 'column', gap: '6px',
  },
  row: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: '12px' },
  rowLabel: { color: '#64748b' },
  rowValue: { color: '#e2e8f0', fontWeight: 500 },
  tokens: { fontSize: '12px', fontWeight: 600 },
  pill: { padding: '2px 7px', borderRadius: '99px', fontSize: '11px', fontWeight: 600 },
  traceRow: { display: 'flex', alignItems: 'center', gap: '6px', fontSize: '12px' },
  traceLabel: { color: '#64748b' },
  traceCode: {
    fontFamily: 'monospace', fontSize: '11px', color: '#94a3b8',
    background: 'rgba(255,255,255,0.05)', padding: '2px 5px', borderRadius: '4px',
    flexGrow: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
  },
  miniBtn: {
    background: 'none', border: '1px solid rgba(255,255,255,0.1)',
    borderRadius: '4px', padding: '2px 5px', cursor: 'pointer',
    color: '#64748b', fontSize: '13px', flexShrink: 0,
  },
  copyBtn: {
    width: '100%', padding: '7px', borderRadius: '8px', fontSize: '12px',
    fontWeight: 600, background: 'rgba(16,185,129,0.1)',
    border: '1px solid rgba(16,185,129,0.3)',
    color: '#6ee7b7', cursor: 'pointer', marginTop: '4px',
    transition: 'all 0.15s',
  },
  copyBtnOk: {
    background: 'rgba(16,185,129,0.25)',
    border: '1px solid rgba(16,185,129,0.6)', color: '#34d399',
  },
};
