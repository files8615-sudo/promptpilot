/**
 * AgentModeView — renders Agent Mode execution timeline
 *
 * Shows:
 *   - Live steps timeline (action chips, thoughts, observations)
 *   - Per-step latency + cost
 *   - Cancel button (calls onCancel prop)
 *   - Final answer prominent block
 *   - Abort indicator if loop was cut short
 */
import React, { useState } from 'react';

const ACTION_ICONS = {
  analyze: '🔍',
  search: '🔎',
  compute: '🧮',
  synthesize: '💡',
  verify: '✅',
  done: '🏁',
};

const ACTION_COLORS = {
  analyze: '#6366f1',
  search: '#06b6d4',
  compute: '#f59e0b',
  synthesize: '#8b5cf6',
  verify: '#10b981',
  done: '#22c55e',
};

export default function AgentModeView({
  result,
  loading = false,
  error = null,
  onCancel = null,
  streamingSteps = [], // for real-time streaming before final result
}) {
  const [expandedStep, setExpandedStep] = useState(null);

  if (loading && streamingSteps.length === 0) {
    return <AgentLoadingState onCancel={onCancel} />;
  }

  if (error) {
    return (
      <div style={styles.error} id="agent-error">
        <span style={{ fontSize: '24px' }}>⚠</span>
        <div>
          <strong>Agent failed</strong>
          <p style={styles.errorMsg}>{String(error)}</p>
        </div>
      </div>
    );
  }

  const steps = result?.steps || streamingSteps;
  const finalAnswer = result?.final_answer || '';
  const meta = result?.meta || {};
  const aborted = meta.aborted;

  return (
    <div style={styles.container} id="agent-result">
      {/* Header */}
      <div style={styles.header}>
        <div style={styles.modeBadge}>
          🤖 <span>Agent Mode</span>
        </div>
        {loading && onCancel && (
          <button id="agent-cancel-btn" style={styles.cancelBtn} onClick={onCancel}>
            ✕ Cancel
          </button>
        )}
      </div>

      {/* Aborted banner */}
      {aborted && (
        <div style={styles.abortBanner} id="agent-abort-banner">
          ⚠ <strong>Agent was stopped:</strong> {meta.abort_reason}
        </div>
      )}

      {/* Steps timeline */}
      {steps.length > 0 && (
        <div style={styles.timeline} id="agent-timeline">
          {steps.map((step, i) => {
            const action = step.action || 'analyze';
            const expanded = expandedStep === i;
            const color = ACTION_COLORS[action] || '#6366f1';
            const icon = ACTION_ICONS[action] || '⚙';
            const isLast = i === steps.length - 1;

            return (
              <div key={i} style={styles.stepRow} id={`agent-step-${i + 1}`}>
                {/* Connector */}
                <div style={styles.connector}>
                  <div style={{ ...styles.stepDot, background: color, boxShadow: `0 0 8px ${color}66` }}>
                    {icon}
                  </div>
                  {!isLast && <div style={styles.connectorLine} />}
                </div>

                {/* Content */}
                <div style={styles.stepContent}>
                  <button
                    style={styles.stepHeader}
                    onClick={() => setExpandedStep(expanded ? null : i)}
                    aria-expanded={expanded}
                  >
                    <span style={{ ...styles.actionChip, background: `${color}22`, color }}>
                      {action.toUpperCase()}
                    </span>
                    <span style={styles.stepThought}>{step.thought}</span>
                    <span style={styles.stepMeta}>
                      {step.latency_ms ? `${step.latency_ms.toFixed(0)}ms` : ''}
                    </span>
                    <span style={{ ...styles.chevron, transform: expanded ? 'rotate(180deg)' : 'rotate(0)' }}>▾</span>
                  </button>

                  {expanded && (
                    <div style={styles.stepDetail}>
                      <div style={styles.detailSection}>
                        <span style={styles.detailLabel}>Action Input</span>
                        <p style={styles.detailText}>{step.action_input || '—'}</p>
                      </div>
                      <div style={styles.detailSection}>
                        <span style={styles.detailLabel}>Observation</span>
                        <p style={styles.detailText}>{step.observation || '—'}</p>
                      </div>
                      <div style={styles.detailMeta}>
                        <span style={styles.metaChip}>💰 ${(step.cost_usd || 0).toFixed(6)}</span>
                        <span style={styles.metaChip}>⚡ {(step.latency_ms || 0).toFixed(0)}ms</span>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            );
          })}

          {/* Loading next step */}
          {loading && (
            <div style={styles.stepRow}>
              <div style={styles.connector}>
                <div style={{ ...styles.stepDot, background: '#6366f1', animation: 'pulse 1s infinite' }}>
                  ⏳
                </div>
              </div>
              <div style={{ ...styles.stepContent, padding: '12px 0' }}>
                <span style={{ color: '#94a3b8', fontSize: '14px' }}>Executing next step…</span>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Final answer */}
      {finalAnswer && (
        <div style={styles.finalAnswer} id="agent-final-answer">
          <div style={styles.finalHeader}>
            <span>🏁</span>
            <strong>Task Complete</strong>
          </div>
          <p style={styles.finalText}>{finalAnswer}</p>
        </div>
      )}

      {/* Meta footer */}
      {meta && (
        <div style={styles.metaRow}>
          <MetaChip icon="📊" label={`${meta.total_steps || 0} steps`} />
          <MetaChip icon="⚡" label={`${(meta.total_latency_ms || 0).toFixed(0)}ms`} />
          <MetaChip icon="💰" label={`$${(meta.total_cost_usd || 0).toFixed(5)}`} />
        </div>
      )}
    </div>
  );
}

function AgentLoadingState({ onCancel }) {
  return (
    <div style={styles.loadingState} id="agent-loading">
      <div style={styles.spinnerRing} />
      <p style={styles.loadingText}>🤖 Agent is planning…</p>
      <p style={styles.loadingHint}>Multi-step execution in progress (max 5 steps)</p>
      {onCancel && (
        <button id="agent-cancel-loading" style={styles.cancelBtnLarge} onClick={onCancel}>
          ✕ Cancel Agent
        </button>
      )}
    </div>
  );
}

function MetaChip({ icon, label }) {
  return (
    <span style={styles.metaChip}>{icon} {label}</span>
  );
}

const styles = {
  container: {
    display: 'flex', flexDirection: 'column', gap: '14px',
    fontFamily: 'Inter, system-ui, sans-serif',
    animation: 'fadeIn 0.3s ease',
  },
  header: { display: 'flex', justifyContent: 'space-between', alignItems: 'center' },
  modeBadge: {
    display: 'inline-flex', alignItems: 'center', gap: '8px',
    padding: '5px 14px', borderRadius: '99px',
    background: 'rgba(6,182,212,0.12)',
    border: '1px solid rgba(6,182,212,0.25)',
    color: '#67e8f9', fontSize: '13px', fontWeight: 600,
  },
  cancelBtn: {
    padding: '6px 14px', borderRadius: '8px',
    background: 'rgba(239,68,68,0.12)',
    border: '1px solid rgba(239,68,68,0.3)',
    color: '#fca5a5', cursor: 'pointer', fontSize: '13px', fontWeight: 600,
  },
  abortBanner: {
    padding: '10px 16px', borderRadius: '8px',
    background: 'rgba(245,158,11,0.1)',
    border: '1px solid rgba(245,158,11,0.25)',
    color: '#fde68a', fontSize: '13px',
  },
  timeline: { display: 'flex', flexDirection: 'column', gap: 0 },
  stepRow: { display: 'flex', gap: '12px', minHeight: '48px' },
  connector: {
    display: 'flex', flexDirection: 'column', alignItems: 'center',
    width: '32px', flexShrink: 0,
  },
  stepDot: {
    width: '32px', height: '32px', borderRadius: '50%',
    display: 'flex', alignItems: 'center', justifyContent: 'center',
    fontSize: '14px', flexShrink: 0,
  },
  connectorLine: {
    width: '2px', flexGrow: 1, minHeight: '12px',
    background: 'rgba(255,255,255,0.08)', margin: '4px 0',
  },
  stepContent: { flexGrow: 1, paddingBottom: '8px' },
  stepHeader: {
    width: '100%', display: 'flex', alignItems: 'center', gap: '8px',
    padding: '8px 0', background: 'none', border: 'none',
    color: '#e2e8f0', cursor: 'pointer', fontSize: '13px', textAlign: 'left',
  },
  actionChip: {
    padding: '2px 8px', borderRadius: '99px', fontSize: '10px',
    fontWeight: 700, letterSpacing: '0.06em', flexShrink: 0,
  },
  stepThought: { flexGrow: 1, color: '#cbd5e1', fontSize: '13px', lineHeight: 1.5 },
  stepMeta: { color: '#64748b', fontSize: '11px', flexShrink: 0 },
  chevron: { transition: 'transform 0.2s', opacity: 0.5, fontSize: '12px' },
  stepDetail: {
    background: 'rgba(255,255,255,0.03)',
    border: '1px solid rgba(255,255,255,0.07)',
    borderRadius: '8px', padding: '12px', marginTop: '4px',
    display: 'flex', flexDirection: 'column', gap: '10px',
  },
  detailSection: { display: 'flex', flexDirection: 'column', gap: '4px' },
  detailLabel: { fontSize: '10px', fontWeight: 700, color: '#64748b', textTransform: 'uppercase', letterSpacing: '0.07em' },
  detailText: { color: '#94a3b8', fontSize: '13px', lineHeight: 1.6, margin: 0, whiteSpace: 'pre-wrap' },
  detailMeta: { display: 'flex', gap: '8px' },
  finalAnswer: {
    background: 'linear-gradient(135deg, rgba(6,182,212,0.08), rgba(99,102,241,0.08))',
    border: '1px solid rgba(6,182,212,0.25)',
    borderRadius: '12px', padding: '20px',
  },
  finalHeader: {
    display: 'flex', gap: '8px', alignItems: 'center',
    color: '#67e8f9', fontWeight: 700, fontSize: '14px', marginBottom: '12px',
  },
  finalText: {
    color: '#f1f5f9', fontSize: '15px', lineHeight: 1.75,
    margin: 0, whiteSpace: 'pre-wrap',
  },
  metaRow: { display: 'flex', gap: '8px', flexWrap: 'wrap', paddingTop: '4px' },
  metaChip: {
    padding: '4px 10px', borderRadius: '99px',
    background: 'rgba(255,255,255,0.06)',
    border: '1px solid rgba(255,255,255,0.1)',
    color: '#94a3b8', fontSize: '12px',
  },
  loadingState: {
    display: 'flex', flexDirection: 'column', alignItems: 'center',
    gap: '12px', padding: '40px 20px',
    background: 'rgba(6,182,212,0.04)',
    border: '1px solid rgba(6,182,212,0.2)',
    borderRadius: '12px',
  },
  spinnerRing: {
    width: '40px', height: '40px', borderRadius: '50%',
    border: '3px solid rgba(6,182,212,0.2)',
    borderTopColor: '#06b6d4',
    animation: 'spin 0.8s linear infinite',
  },
  loadingText: { color: '#67e8f9', fontSize: '16px', fontWeight: 600, margin: 0 },
  loadingHint: { color: '#64748b', fontSize: '13px', margin: 0 },
  cancelBtnLarge: {
    padding: '8px 20px', borderRadius: '10px',
    background: 'rgba(239,68,68,0.12)',
    border: '1px solid rgba(239,68,68,0.3)',
    color: '#fca5a5', cursor: 'pointer', fontSize: '14px', fontWeight: 600,
  },
  error: {
    display: 'flex', gap: '14px', alignItems: 'flex-start',
    padding: '16px', borderRadius: '10px',
    background: 'rgba(239,68,68,0.08)',
    border: '1px solid rgba(239,68,68,0.25)',
    color: '#fca5a5',
  },
  errorMsg: { margin: '4px 0 0', color: '#fca5a5', fontSize: '13px' },
};
