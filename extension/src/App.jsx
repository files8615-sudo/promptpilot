import { useEffect, useState, lazy, Suspense } from "react";
import { useStore } from "./store";
import { getStoredValue, setStoredValue } from "./storage";
import AuthForm from "./components/AuthForm";
import PromptForm from "./components/PromptForm";
import AnalysisResult from "./components/AnalysisResult";
import { useBackgroundEvents } from "./hooks/useBackgroundEvents";
import { AuthState } from "./authBroker";

// Lazy-load new panels (code-split for performance)
const HistoryPanel   = lazy(() => import("./components/HistoryPanel"));
const TemplatesPanel = lazy(() => import("./components/TemplatesPanel"));
const AnalyticsPanel = lazy(() => import("./components/AnalyticsPanel"));

const FREE_PROMPTS_LIMIT = 3;

// ── Tab definitions ──────────────────────────────────────────────────────────
const TABS = [
  { id: "optimize",  icon: "⚡", label: "Optimize"  },
  { id: "history",   icon: "📜", label: "History"   },
  { id: "templates", icon: "📝", label: "Templates" },
  { id: "analytics", icon: "📊", label: "Stats"     },
];

function TabBar({ active, onChange }) {
  return (
    <nav className="pp-tab-bar" role="tablist" aria-label="PromptPilot navigation">
      {TABS.map(t => (
        <button
          key={t.id}
          role="tab"
          id={`pp-tab-${t.id}`}
          aria-selected={active === t.id}
          aria-controls={`pp-tabpanel-${t.id}`}
          className={`pp-tab ${active === t.id ? "pp-tab--active" : ""}`}
          onClick={() => onChange(t.id)}
        >
          <span className="pp-tab-icon" aria-hidden="true">{t.icon}</span>
          <span className="pp-tab-label">{t.label}</span>
        </button>
      ))}
    </nav>
  );
}

// ── Animated Sync Badge ─────────────────────────────────────────────────────
function SyncBadge({ syncState }) {
  const cls =
    syncState === "live"   ? "sync-badge sync-badge--live"    :
    syncState === "stale"  ? "sync-badge sync-badge--stale"   :
                             "sync-badge sync-badge--offline";
  return (
    <span
      className={cls}
      data-testid="sync-state-badge"
      data-sync-state={syncState}
    >
      {syncState === "live" && <span className="badge-dot" aria-hidden="true" />}
      {syncState === "live"   ? "Live"    :
       syncState === "stale"  ? "◑ Stale" : "○ Offline"}
    </span>
  );
}

// ── Auth FSM Hint (shown during transitional states) ────────────────────────
function AuthFsmHint({ fsmState }) {
  if (fsmState === AuthState.RESTORING) {
    return <span className="auth-fsm-hint auth-fsm-hint--restoring">Restoring…</span>;
  }
  if (fsmState === AuthState.REFRESHING) {
    return <span className="auth-fsm-hint auth-fsm-hint--refreshing">Refreshing…</span>;
  }
  if (fsmState === AuthState.SESSION_CORRUPTED) {
    return <span className="auth-fsm-hint auth-fsm-hint--corrupted">Session Reset</span>;
  }
  return null;
}

// ── Free Usage Indicator ─────────────────────────────────────────────────────
function FreeUsesLeft({ used, limit }) {
  return (
    <div className="free-uses-left">
      <div className="free-uses-pips">
        {Array.from({ length: limit }).map((_, i) => (
          <div key={i} className={`pip${i < used ? " pip--used" : ""}`} />
        ))}
      </div>
      <span>{limit - used} free {limit - used === 1 ? "analysis" : "analyses"} left</span>
    </div>
  );
}

// ── Main App ─────────────────────────────────────────────────────────────────
export default function App() {
  const {
    authMode, session, analysisResult, liveROI, syncState, authFsmState,
    isBusy, error, forceUiRequirements, globalDisabled,
    featureInlineDisabled, featureSuggestionDisabled,
    currentHost, disabledHosts, localPromptsCount,
    setAuthMode, initializeStore, handleAuthSubmit,
    handleAnalyze, handleLogout, toggleSetting, handleToggleCurrentHost,
  } = useStore();

  useBackgroundEvents();

  const [onboardingReady, setOnboardingReady] = useState(false);
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [activeTab, setActiveTab] = useState("optimize");

  useEffect(() => { initializeStore(); }, [initializeStore]);

  // Persist last-used tab
  useEffect(() => {
    getStoredValue("pi_onboarding_dismissed").then((v) => {
      setShowOnboarding(!v);
      setOnboardingReady(true);
    });
    getStoredValue("pp_last_tab").then((t) => { if (t) setActiveTab(t); });
  }, []);

  const handleTabChange = (id) => {
    setActiveTab(id);
    setStoredValue("pp_last_tab", id);
  };

  async function dismissOnboarding() {
    await setStoredValue("pi_onboarding_dismissed", true);
    setShowOnboarding(false);
  }

  const isCurrentHostDisabled = currentHost ? disabledHosts.includes(currentHost) : false;
  const hitFreeLimit = !session && localPromptsCount >= FREE_PROMPTS_LIMIT;

  return (
    <div className="popup aurora-bg">
      {/* ── Aurora Background Blobs (CSS-animated, z-index 0) ── */}
      <div className="aurora-blob aurora-blob--1" aria-hidden="true" />
      <div className="aurora-blob aurora-blob--2" aria-hidden="true" />
      <div className="aurora-blob aurora-blob--3" aria-hidden="true" />

      {/* ── Header ── */}
      <header className="header">
        <div className="header-top">
          <h1>⚡ PromptPilot</h1>
          <div className="header-actions">
            <AuthFsmHint fsmState={authFsmState} />
            <SyncBadge syncState={syncState} />
            {session && (
              <button className="btn-logout" onClick={handleLogout}>
                Sign out
              </button>
            )}
          </div>
        </div>
        <p className="header-subtitle">
          On AI sites: <kbd>Alt+Shift+O</kbd> to optimize · <kbd>Alt+Shift+P</kbd> for card
        </p>
      </header>

      {/* ── Tab Bar ── */}
      <TabBar active={activeTab} onChange={handleTabChange} />

      <div className="popup-body">
        {/* ── Tab Panels ── */}
        <div
          id={`pp-tabpanel-${activeTab}`}
          role="tabpanel"
          aria-labelledby={`pp-tab-${activeTab}`}
        >
          {activeTab === "history" && (
            <Suspense fallback={<div className="pp-empty pp-thinking">Loading</div>}>
              <HistoryPanel />
            </Suspense>
          )}
          {activeTab === "templates" && (
            <Suspense fallback={<div className="pp-empty pp-thinking">Loading</div>}>
              <TemplatesPanel />
            </Suspense>
          )}
          {activeTab === "analytics" && (
            <Suspense fallback={<div className="pp-empty pp-thinking">Loading</div>}>
              <AnalyticsPanel />
            </Suspense>
          )}
        </div>

        {/* ── Optimize tab content (existing) ── */}
        {activeTab === "optimize" && (
          <>
            {/* ── Onboarding ── */}
            {onboardingReady && showOnboarding && (
              <div className="onboarding-banner animate-in">
                <p>
                  Inline tools run on <strong style={{ color: "#a5b4fc" }}>supported AI chat sites</strong>.
                  Selected text is sent to your API for optimization. Use the toggles below to control features per-site.
                </p>
                <button type="button" className="pi-mode-btn" onClick={dismissOnboarding}>
                  Got it
                </button>
              </div>
            )}

            {/* ── Feature Toggles Card ── */}
            <div className="card animate-in">
              <h2>Controls</h2>

              <label className="toggle-row toggle-row--premium">
                <div className="toggle-row__icon" style={{ background: "rgba(99,102,241,0.14)", color: "#a5b4fc" }}>
                  ✨
                </div>
                <div className="toggle-row__text">
                  <span className="toggle-row__title">Disable input suggestions</span>
                  <span className="toggle-row__desc">Turn off auto-complete while typing</span>
                </div>
                <input
                  type="checkbox"
                  id="feature-suggestion-toggle"
                  checked={featureSuggestionDisabled}
                  onChange={(e) => toggleSetting("pi_feature_suggestion_disabled", "featureSuggestionDisabled", e.target.checked)}
                  disabled={isBusy || globalDisabled}
                />
              </label>

              <label className="toggle-row toggle-row--premium">
                <div className="toggle-row__icon" style={{ background: "rgba(16,185,129,0.14)", color: "#34d399" }}>
                  🪄
                </div>
                <div className="toggle-row__text">
                  <span className="toggle-row__title">Disable text selection panel</span>
                  <span className="toggle-row__desc">Hide the popup when highlighting text</span>
                </div>
                <input
                  type="checkbox"
                  id="feature-inline-toggle"
                  checked={featureInlineDisabled}
                  onChange={(e) => toggleSetting("pi_feature_inline_disabled", "featureInlineDisabled", e.target.checked)}
                  disabled={isBusy || globalDisabled}
                />
              </label>

              <div className="toggle-divider">
                <label className="toggle-row">
                  <input
                    type="checkbox"
                    id="global-disable-toggle"
                    checked={globalDisabled}
                    onChange={(e) => toggleSetting("pi_global_disabled", "globalDisabled", e.target.checked)}
                    disabled={isBusy}
                  />
                  <span><strong style={{ color: "#f0f4ff" }}>Disable entirely</strong></span>
                </label>
              </div>

              {currentHost && (
                <label className="toggle-row">
                  <input
                    type="checkbox"
                    id="site-disable-toggle"
                    checked={isCurrentHostDisabled}
                    onChange={(e) => handleToggleCurrentHost(e.target.checked)}
                    disabled={isBusy || globalDisabled}
                  />
                  <span>
                    Disable on <strong style={{ color: "#a5b4fc" }}>{currentHost}</strong>
                  </span>
                </label>
              )}
            </div>

            {/* ── Auth / Prompt flow ── */}
            {hitFreeLimit ? (
              <div className="free-tier-banner animate-in">
                <p>🎉 You&apos;ve used all {FREE_PROMPTS_LIMIT} free analyses!</p>
                <p style={{ fontWeight: 400, color: "#94a3b8", margin: "0 0 12px", fontSize: "11px" }}>
                  Sign up to save your optimized prompts and keep going.
                </p>
                <AuthForm
                  mode={authMode}
                  busy={isBusy}
                  onSubmit={handleAuthSubmit}
                  onGoogleAuth={useStore.getState().handleGoogleAuthSubmit}
                  onToggleMode={() => setAuthMode(authMode === "login" ? "register" : "login")}
                />
              </div>
            ) : !session && localPromptsCount > 0 ? (
              <div className="animate-in">
                <FreeUsesLeft used={localPromptsCount} limit={FREE_PROMPTS_LIMIT} />
                <PromptForm
                  busy={isBusy}
                  onSubmit={handleAnalyze}
                  forceUiRequirements={forceUiRequirements}
                  onToggleForceUiRequirements={(val) => toggleSetting("pi_force_ui_requirements", "forceUiRequirements", val)}
                />
                <div style={{ marginTop: "8px" }}>
                  <button
                    className="pi-mode-btn"
                    style={{ width: "100%" }}
                    onClick={() => useStore.setState({ localPromptsCount: FREE_PROMPTS_LIMIT })}
                  >
                    Sign up to save progress →
                  </button>
                </div>
              </div>
            ) : !session && localPromptsCount === 0 ? (
              <div className="animate-in">
                <div style={{ marginBottom: "8px", fontSize: "11px", color: "#526070" }}>
                  ✨ Try free — {FREE_PROMPTS_LIMIT} analyses with no account needed
                </div>
                <PromptForm
                  busy={isBusy}
                  onSubmit={handleAnalyze}
                  forceUiRequirements={forceUiRequirements}
                  onToggleForceUiRequirements={(val) => toggleSetting("pi_force_ui_requirements", "forceUiRequirements", val)}
                />
                <div style={{ marginTop: "8px" }}>
                  <button
                    className="pi-mode-btn"
                    style={{ width: "100%" }}
                    onClick={() => useStore.setState({ localPromptsCount: FREE_PROMPTS_LIMIT })}
                  >
                    Already have an account? Sign in →
                  </button>
                </div>
              </div>
            ) : (
              <PromptForm
                busy={isBusy}
                onSubmit={handleAnalyze}
                forceUiRequirements={forceUiRequirements}
                onToggleForceUiRequirements={(val) => toggleSetting("pi_force_ui_requirements", "forceUiRequirements", val)}
              />
            )}

            {/* ── Error ── */}
            {error && <p className="error animate-in">{error}</p>}

            {/* ── Result ── */}
            {analysisResult && (
              <AnalysisResult result={analysisResult} liveROI={liveROI} />
            )}
          </>
        )}
      </div>
    </div>
  );
}
