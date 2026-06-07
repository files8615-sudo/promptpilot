/**
 * Extension: ModeSelector component
 * Compact mode switcher that fits in the extension popup.
 */

const MODES = [
  { id: "default",   icon: "⚡", label: "Standard",  color: "#6366f1" },
  { id: "reasoning", icon: "🧠", label: "Reasoning", color: "#8b5cf6", pro: true },
  { id: "agent",     icon: "🤖", label: "Agent",     color: "#06b6d4", pro: true },
  { id: "developer", icon: "🛠️", label: "Dev",       color: "#10b981" },
];

export default function ModeSelector({ mode, onChange, isPro = false }) {
  return (
    <div
      role="group"
      aria-label="Select mode"
      style={{ display: "flex", gap: "6px" }}
    >
      {MODES.map((m) => {
        const locked = m.pro && !isPro;
        const active = mode === m.id;
        return (
          <button
            key={m.id}
            id={`ext-mode-${m.id}`}
            type="button"
            title={locked ? `${m.label} (PRO only)` : m.label}
            aria-pressed={active}
            disabled={locked}
            onClick={() => !locked && onChange(m.id)}
            style={{
              flex: "1 1 0",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: "3px",
              padding: "8px 4px",
              borderRadius: "10px",
              border: `1.5px solid ${active ? m.color : "rgba(255,255,255,0.07)"}`,
              background: active
                ? `${m.color}20`
                : "rgba(255,255,255,0.03)",
              opacity: locked ? 0.35 : 1,
              cursor: locked ? "not-allowed" : "pointer",
              transition: "all 0.18s cubic-bezier(0.4,0,0.2,1)",
              boxShadow: active ? `0 0 12px ${m.color}30` : "none",
              width: "auto",
              minWidth: 0,
            }}
          >
            <span style={{ fontSize: "15px", lineHeight: 1 }}>{m.icon}</span>
            <span style={{
              fontSize: "9px",
              fontWeight: 700,
              letterSpacing: "0.04em",
              color: active ? m.color : "#64748b",
              transition: "color 0.18s",
            }}>
              {m.label}
            </span>
            {locked && (
              <span style={{ fontSize: "8px", opacity: 0.6 }}>PRO</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
