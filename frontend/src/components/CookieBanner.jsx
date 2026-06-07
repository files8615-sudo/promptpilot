import React, { useState, useEffect } from 'react';

const CONSENT_KEY = 'aegis_cookie_consent';

/**
 * CookieBanner
 * ─────────────
 * ePrivacy-compliant cookie consent banner. Renders on first visit (or after
 * consent is cleared). Writes consent choice to localStorage and dispatches a
 * custom 'cookieConsent' event that other scripts can listen to before
 * initialising analytics / marketing trackers.
 *
 * Usage: Mount once at app root level (e.g. in App.jsx or layout.tsx).
 */
export default function CookieBanner() {
  const [visible, setVisible] = useState(false);
  const [showManage, setShowManage] = useState(false);
  const [analytics, setAnalytics] = useState(false);
  const [functional, setFunctional] = useState(true);

  useEffect(() => {
    const stored = localStorage.getItem(CONSENT_KEY);
    if (!stored) setVisible(true);
  }, []);

  const dispatchConsent = (prefs) => {
    try {
      window.dispatchEvent(new CustomEvent('cookieConsent', { detail: prefs }));
    } catch(e) {
      // ignore JSON parse error
    }
  };

  const acceptAll = () => {
    const prefs = { necessary: true, functional: true, analytics: true, timestamp: Date.now() };
    localStorage.setItem(CONSENT_KEY, JSON.stringify(prefs));
    dispatchConsent(prefs);
    setVisible(false);
  };

  const rejectNonEssential = () => {
    const prefs = { necessary: true, functional: false, analytics: false, timestamp: Date.now() };
    localStorage.setItem(CONSENT_KEY, JSON.stringify(prefs));
    dispatchConsent(prefs);
    setVisible(false);
  };

  const savePreferences = () => {
    const prefs = { necessary: true, functional, analytics, timestamp: Date.now() };
    localStorage.setItem(CONSENT_KEY, JSON.stringify(prefs));
    dispatchConsent(prefs);
    setVisible(false);
  };

  if (!visible) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Cookie consent"
      id="cookie-banner"
      className="fixed bottom-0 left-0 right-0 z-[9999] bg-white dark:bg-slate-900 border-t border-slate-200 dark:border-slate-700 shadow-2xl"
    >
      <div className="max-w-5xl mx-auto px-6 py-5">
        {!showManage ? (
          /* ── Main banner ── */
          <div className="flex flex-col sm:flex-row sm:items-center gap-4">
            <div className="flex-1 text-sm text-slate-600 dark:text-slate-300">
              <p className="font-semibold text-slate-900 dark:text-white mb-1">
                🍪 We use cookies
              </p>
              <p>
                We use strictly necessary cookies to keep you logged in, and optional cookies for
                preferences and analytics. See our{' '}
                <a href="/cookies" className="text-indigo-600 dark:text-indigo-400 underline">
                  Cookie Policy
                </a>{' '}
                and{' '}
                <a href="/privacy" className="text-indigo-600 dark:text-indigo-400 underline">
                  Privacy Policy
                </a>.
              </p>
            </div>
            <div className="flex flex-wrap gap-2 shrink-0">
              <button
                id="cookie-manage-btn"
                onClick={() => setShowManage(true)}
                className="px-4 py-2 text-sm rounded-lg border border-slate-300 dark:border-slate-600 text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-800 transition"
              >
                Manage
              </button>
              <button
                id="cookie-reject-btn"
                onClick={rejectNonEssential}
                className="px-4 py-2 text-sm rounded-lg border border-slate-300 dark:border-slate-600 text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-800 transition"
              >
                Reject Non-Essential
              </button>
              <button
                id="cookie-accept-btn"
                onClick={acceptAll}
                className="px-4 py-2 text-sm rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white font-medium transition"
              >
                Accept All
              </button>
            </div>
          </div>
        ) : (
          /* ── Manage preferences panel ── */
          <div>
            <h3 className="text-base font-semibold text-slate-900 dark:text-white mb-4">
              Cookie Preferences
            </h3>
            <div className="space-y-3">
              {/* Necessary — always on */}
              <div className="flex items-center justify-between p-3 rounded-lg bg-slate-50 dark:bg-slate-800">
                <div>
                  <p className="text-sm font-medium text-slate-800 dark:text-slate-100">Strictly Necessary</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                    Required for authentication and security. Cannot be disabled.
                  </p>
                </div>
                <span className="text-xs text-green-600 dark:text-green-400 font-semibold">Always On</span>
              </div>

              {/* Functional */}
              <label className="flex items-center justify-between p-3 rounded-lg bg-slate-50 dark:bg-slate-800 cursor-pointer">
                <div>
                  <p className="text-sm font-medium text-slate-800 dark:text-slate-100">Functional</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                    Remembers your theme and display preferences.
                  </p>
                </div>
                <input
                  id="cookie-functional-toggle"
                  type="checkbox"
                  checked={functional}
                  onChange={(e) => setFunctional(e.target.checked)}
                  className="h-4 w-4 rounded accent-indigo-600"
                />
              </label>

              {/* Analytics */}
              <label className="flex items-center justify-between p-3 rounded-lg bg-slate-50 dark:bg-slate-800 cursor-pointer">
                <div>
                  <p className="text-sm font-medium text-slate-800 dark:text-slate-100">Analytics</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                    Aggregate statistics (Google Analytics, IP anonymised).
                  </p>
                </div>
                <input
                  id="cookie-analytics-toggle"
                  type="checkbox"
                  checked={analytics}
                  onChange={(e) => setAnalytics(e.target.checked)}
                  className="h-4 w-4 rounded accent-indigo-600"
                />
              </label>
            </div>

            <div className="flex gap-2 mt-4">
              <button
                onClick={() => setShowManage(false)}
                className="px-4 py-2 text-sm rounded-lg border border-slate-300 dark:border-slate-600 text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-800 transition"
              >
                Back
              </button>
              <button
                id="cookie-save-preferences-btn"
                onClick={savePreferences}
                className="px-4 py-2 text-sm rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white font-medium transition"
              >
                Save Preferences
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
