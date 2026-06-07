/**
 * DeepReasoningView — renders Deep Reasoning mode results
 *
 * Shows:
 *   - "Thinking..." indicator during loading
 *   - Numbered reasoning steps (collapsible)
 *   - Verification block
 *   - Final concise answer (prominent)
 *   - Cost + latency metadata
 */
import React, { useState } from 'react';

export default function DeepReasoningView({ result, loading = false, error = null }) {
  const [stepsExpanded, setStepsExpanded] = useState(true);
  const [verifyExpanded, setVerifyExpanded] = useState(false);

  if (loading) return <ThinkingIndicator />;

  if (error) {
    return (
      <div style={styles.error} id="reasoning-error">
        <span style={styles.errorIcon}>⚠</span>
        <div>
          <strong>Reasoning failed</strong>
          <p style={styles.errorMsg}>{String(error)}</p>
        </div>
      </div>
    );
  }

  if (!result) return null;

  const { reasoning_steps = [], verification = '', final_answer = '', meta = {} } = result;

  return (
    <div style={styles.container} id="reasoning-result">
      {/* Mode badge */}
      <div style={styles.modeBadge}>
        <span>🧠</span>
        <span>Deep Reasoning</span>
        <span style={styles.modelPill}>{meta.model_used || 'high-tier'}</span>
      </div>

      {/* Reasoning steps */}
      {reasoning_steps.length > 0 && (
        <Section
          id="reasoning-steps-section"
          icon="🔍"
          title={`Step-by-Step Reasoning (${reasoning_steps.length} steps)`}
          expanded={stepsExpanded}
          onToggle={() => setStepsExpanded((e) => !e)}
          accentColor="#8b5cf6"
        >
          <ol style={styles.stepList}>
            {reasoning_steps.map((step, i) => (
              <li key={i} style={styles.stepItem}>
                <span style={styles.stepNum}>{i + 1}</span>
                <span style={styles.stepText}>{step}</span>
              </li>
            ))}
          </ol>
        </Section>
      )}

      {/* Verification */}
      {verification && (
        <Section
          id="verification-section"
          icon="✅"
          title="Verification Check"
          expanded={verifyExpanded}
          onToggle={() => setVerifyExpanded((e) => !e)}
          accentColor="#10b981"
        >
          <p style={styles.verifyText}>{verification}</p>
        </Section>
      )}

      {/* Final answer — always visible, prominent */}
      <div style={styles.finalAnswer} id="reasoning-final-answer">
        <div style={styles.finalHeader}>
          <span>💡</span>
          <strong>Final Answer</strong>
        </div>
        <p style={styles.finalText}>{final_answer}</p>
      </div>

      {/* Meta footer */}
      <div style={styles.metaRow}>
        <MetaChip icon="⚡" label={`${(meta.latency_ms || 0).toFixed(0)}ms`} />
        <MetaChip icon="🪙" label={`${meta.tokens_used || 0} tokens`} />
        <MetaChip icon="💰" label={`$${(meta.cost_usd || 0).toFixed(5)}`} />
      </div>
    </div>
  );
}

// ── Sub-components ────────────────────────────────────────────

function ThinkingIndicator() {
  return (
    <div style={styles.thinking} id="reasoning-thinking">
      <div style={styles.thinkingDots}>
        {[0, 1, 2].map((i) => (
          <span key={i} style={{ ...styles.dot, animationDelay: `${i * 0.2}s` }} />
        ))}
      </div>
      <span style={styles.thinkingText}>Thinking step-by-step…</span>
      <p style={styles.thinkingHint}>Deep Reasoning analyses your query before answering</p>
    </div>
  );
}

function Section({ id, icon, title, expanded, onToggle, accentColor, children }) {
  return (
    <div style={{ ...styles.section, borderLeftColor: accentColor }} id={id}>
      <button style={styles.sectionHeader} onClick={onToggle} aria-expanded={expanded}>
        <span>{icon}</span>
        <span style={styles.sectionTitle}>{title}</span>
        <span style={{ ...styles.chevron, transform: expanded ? 'rotate(180deg)' : 'rotate(0deg)' }}>▾</span>
      </button>
      {expanded && <div style={styles.sectionBody}>{children}</div>}
    </div>
  );
}

function MetaChip({ icon, label }) {
  return (
    <span style={styles.metaChip}>
      {icon} {label}
    </span>
  );
}

// ── Styles ────────────────────────────────────────────────────

const styles = {
  container: {
    display: 'flex', flexDirection: 'column', gap: '12px',
    fontFamily: 'Inter, system-ui, sans-serif',
    animation: 'fadeIn 0.3s ease',
  },
  modeBadge: {
    display: 'inline-flex', alignItems: 'center', gap: '8px',
    padding: '5px 12px', borderRadius: '99px',
    background: 'rgba(139,92,246,0.15)',
    border: '1px solid rgba(139,92,246,0.3)',
    color: '#c4b5fd', fontSize: '13px', fontWeight: 600,
    width: 'fit-content',
  },
  modelPill: {
    background: 'rgba(139,92,246,0.25)', padding: '2px 8px',
    borderRadius: '99px', fontSize: '11px',
  },
  section: {
    background: 'rgba(255,255,255,0.03)',
    border: '1px solid rgba(255,255,255,0.08)',
    borderLeft: '3px solid',
    borderRadius: '10px',
    overflow: 'hidden',
  },
  sectionHeader: {
    width: '100%', display: 'flex', alignItems: 'center', gap: '8px',
    padding: '12px 16px', background: 'none', border: 'none',
    color: '#e2e8f0', cursor: 'pointer', fontSize: '14px', fontWeight: 600,
    textAlign: 'left',
  },
  sectionTitle: { flexGrow: 1 },
  chevron: { transition: 'transform 0.2s', opacity: 0.6 },
  sectionBody: { padding: '0 16px 16px' },
  stepList: { margin: 0, padding: '4px 0 0 0', listStyle: 'none', display: 'flex', flexDirection: 'column', gap: '8px' },
  stepItem: {
    display: 'flex', gap: '12px', alignItems: 'flex-start',
    padding: '8px 0', borderBottom: '1px solid rgba(255,255,255,0.05)',
  },
  stepNum: {
    flexShrink: 0, width: '22px', height: '22px', borderRadius: '50%',
    background: 'rgba(139,92,246,0.25)', color: '#c4b5fd',
    display: 'flex', alignItems: 'center', justifyContent: 'center',
    fontSize: '11px', fontWeight: 700, marginTop: '1px',
  },
  stepText: { color: '#cbd5e1', fontSize: '14px', lineHeight: 1.6 },
  verifyText: { color: '#6ee7b7', fontSize: '14px', lineHeight: 1.7, margin: 0 },
  finalAnswer: {
    background: 'linear-gradient(135deg, rgba(139,92,246,0.1), rgba(6,182,212,0.08))',
    border: '1px solid rgba(139,92,246,0.3)',
    borderRadius: '12px', padding: '20px',
  },
  finalHeader: {
    display: 'flex', gap: '8px', alignItems: 'center',
    color: '#c4b5fd', fontWeight: 700, fontSize: '14px', marginBottom: '12px',
  },
  finalText: {
    color: '#f1f5f9', fontSize: '15px', lineHeight: 1.75,
    margin: 0, whiteSpace: 'pre-wrap',
  },
  metaRow: {
    display: 'flex', gap: '8px', flexWrap: 'wrap', paddingTop: '4px',
  },
  metaChip: {
    padding: '4px 10px', borderRadius: '99px',
    background: 'rgba(255,255,255,0.06)',
    border: '1px solid rgba(255,255,255,0.1)',
    color: '#94a3b8', fontSize: '12px',
  },
  thinking: {
    display: 'flex', flexDirection: 'column', alignItems: 'center',
    gap: '12px', padding: '40px 20px',
    background: 'rgba(139,92,246,0.05)',
    border: '1px solid rgba(139,92,246,0.2)',
    borderRadius: '12px',
  },
  thinkingDots: { display: 'flex', gap: '8px', alignItems: 'center' },
  dot: {
    width: '10px', height: '10px', borderRadius: '50%',
    background: '#8b5cf6', animation: 'bounce 1s infinite ease-in-out',
  },
  thinkingText: { color: '#c4b5fd', fontSize: '16px', fontWeight: 600 },
  thinkingHint: { color: '#64748b', fontSize: '13px', margin: 0 },
  error: {
    display: 'flex', gap: '14px', alignItems: 'flex-start',
    padding: '16px', borderRadius: '10px',
    background: 'rgba(239,68,68,0.08)',
    border: '1px solid rgba(239,68,68,0.25)',
    color: '#fca5a5',
  },
  errorIcon: { fontSize: '22px' },
  errorMsg: { margin: '4px 0 0', color: '#fca5a5', fontSize: '13px' },
};
