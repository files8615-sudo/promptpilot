/**
 * AdvancedModeSelector — mode toggle component
 * Renders the three advanced mode options: Deep Reasoning, Agent, Developer
 *
 * Usage:
 *   <AdvancedModeSelector mode={mode} onChange={setMode} plan={userPlan} />
 */
import React, { useState } from 'react';

const MODES = [
  {
    id: 'default',
    label: 'Standard',
    icon: '⚡',
    description: 'Fast, cost-efficient analysis',
    color: '#6366f1',
    badge: null,
  },
  {
    id: 'reasoning',
    label: 'Deep Reasoning',
    icon: '🧠',
    description: 'Step-by-step thinking + verification',
    color: '#8b5cf6',
    badge: 'PRO',
    warning: 'Uses high-tier model • Higher cost (~$0.01–0.05)',
  },
  {
    id: 'agent',
    label: 'Agent Mode',
    icon: '🤖',
    description: 'Multi-step autonomous task execution',
    color: '#06b6d4',
    badge: 'PRO',
    warning: 'Up to 5 steps • Max $0.10 budget • ~60s',
  },
  {
    id: 'developer',
    label: 'Dev Mode',
    icon: '🛠️',
    description: 'Full debug metadata overlay',
    color: '#10b981',
    badge: null,
  },
];

export default function AdvancedModeSelector({ mode = 'default', onChange, plan = 'free', disabled = false }) {
  const [expanded, setExpanded] = useState(false);
  const activeMode = MODES.find((m) => m.id === mode) || MODES[0];
  const isPro = plan !== 'free';

  return (
    <div className="advanced-mode-selector" style={styles.container}>
      {/* Compact trigger */}
      <button
        id="mode-selector-trigger"
        style={{ ...styles.trigger, borderColor: activeMode.color, opacity: disabled ? 0.5 : 1 }}
        onClick={() => !disabled && setExpanded((e) => !e)}
        aria-haspopup="listbox"
        aria-expanded={expanded}
        disabled={disabled}
      >
        <span style={styles.triggerIcon}>{activeMode.icon}</span>
        <span style={styles.triggerLabel}>{activeMode.label}</span>
        <span style={{ ...styles.chevron, transform: expanded ? 'rotate(180deg)' : 'rotate(0deg)' }}>▾</span>
      </button>

      {/* Dropdown */}
      {expanded && (
        <div style={styles.dropdown} role="listbox" aria-label="Select mode">
          <p style={styles.dropdownTitle}>Select Mode</p>
          {MODES.map((m) => {
            const locked = m.badge === 'PRO' && !isPro;
            const selected = m.id === mode;
            return (
              <button
                key={m.id}
                id={`mode-option-${m.id}`}
                style={{
                  ...styles.option,
                  ...(selected ? styles.optionSelected : {}),
                  ...(locked ? styles.optionLocked : {}),
                  borderLeftColor: m.color,
                }}
                onClick={() => {
                  if (locked) return;
                  onChange(m.id);
                  setExpanded(false);
                }}
                role="option"
                aria-selected={selected}
                aria-disabled={locked}
                disabled={locked}
              >
                <span style={styles.optionIcon}>{m.icon}</span>
                <div style={styles.optionText}>
                  <div style={styles.optionRow}>
                    <span style={styles.optionLabel}>{m.label}</span>
                    {m.badge && (
                      <span style={{
                        ...styles.badge,
                        backgroundColor: locked ? '#4b5563' : m.color,
                      }}>
                        {locked ? '🔒 PRO' : m.badge}
                      </span>
                    )}
                  </div>
                  <span style={styles.optionDesc}>{m.description}</span>
                  {m.warning && !locked && (
                    <span style={styles.optionWarning}>⚠ {m.warning}</span>
                  )}
                </div>
                {selected && <span style={{ ...styles.checkmark, color: m.color }}>✓</span>}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ── Styles ────────────────────────────────────────────────────

const styles = {
  container: {
    position: 'relative',
    display: 'inline-block',
    fontFamily: 'Inter, system-ui, sans-serif',
  },
  trigger: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    padding: '8px 14px',
    borderRadius: '10px',
    border: '1.5px solid',
    background: 'rgba(255,255,255,0.04)',
    cursor: 'pointer',
    color: '#e2e8f0',
    fontSize: '14px',
    fontWeight: 600,
    transition: 'all 0.2s',
    backdropFilter: 'blur(8px)',
  },
  triggerIcon: { fontSize: '16px' },
  triggerLabel: { flexGrow: 1 },
  chevron: {
    fontSize: '12px',
    transition: 'transform 0.2s',
    opacity: 0.7,
  },
  dropdown: {
    position: 'absolute',
    top: 'calc(100% + 8px)',
    left: 0,
    zIndex: 100,
    background: '#1e1e2e',
    border: '1px solid rgba(255,255,255,0.1)',
    borderRadius: '14px',
    padding: '12px',
    minWidth: '280px',
    boxShadow: '0 20px 60px rgba(0,0,0,0.5)',
    display: 'flex',
    flexDirection: 'column',
    gap: '6px',
  },
  dropdownTitle: {
    color: '#94a3b8',
    fontSize: '11px',
    fontWeight: 700,
    textTransform: 'uppercase',
    letterSpacing: '0.08em',
    marginBottom: '4px',
    paddingLeft: '4px',
  },
  option: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '10px',
    padding: '10px 12px',
    borderRadius: '10px',
    border: 'none',
    borderLeft: '3px solid transparent',
    background: 'transparent',
    cursor: 'pointer',
    color: '#e2e8f0',
    textAlign: 'left',
    transition: 'background 0.15s',
  },
  optionSelected: { background: 'rgba(255,255,255,0.07)' },
  optionLocked: { opacity: 0.5, cursor: 'not-allowed' },
  optionIcon: { fontSize: '20px', marginTop: '2px', flexShrink: 0 },
  optionText: { display: 'flex', flexDirection: 'column', gap: '2px', flexGrow: 1 },
  optionRow: { display: 'flex', alignItems: 'center', gap: '8px' },
  optionLabel: { fontSize: '14px', fontWeight: 600, color: '#f1f5f9' },
  optionDesc: { fontSize: '12px', color: '#94a3b8' },
  optionWarning: { fontSize: '11px', color: '#f59e0b', marginTop: '2px' },
  badge: {
    padding: '2px 7px',
    borderRadius: '99px',
    fontSize: '10px',
    fontWeight: 700,
    color: '#fff',
    letterSpacing: '0.05em',
  },
  checkmark: { fontSize: '18px', fontWeight: 700, flexShrink: 0, marginTop: '2px' },
};
