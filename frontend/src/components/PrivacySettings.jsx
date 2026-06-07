import React, { useState, useEffect, useCallback } from 'react';
import { API_BASE_URL } from '../config';

/**
 * PrivacySettings
 * ────────────────
 * GDPR / CCPA self-service rights dashboard.
 *
 * Provides:
 *  - Prompt cache opt-in toggle  (GDPR Art. 7  — withdraw consent)
 *  - Download Data               (GDPR Art. 15/20 — access / portability)
 *  - Delete Account              (GDPR Art. 17 — erasure)
 *
 * Expects `getAuthHeaders()` from the AuthContext to be passed as a prop.
 */

const Toggle = ({ id, checked, onChange, label, description, disabled = false }) => (
  <div className="flex items-start gap-4 p-4 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900">
    <div className="flex-1">
      <p className="text-sm font-medium text-slate-900 dark:text-white">{label}</p>
      {description && (
        <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5 leading-relaxed">{description}</p>
      )}
    </div>
    <button
      id={id}
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => !disabled && onChange(!checked)}
      className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2 ${
        checked ? 'bg-indigo-600' : 'bg-slate-300 dark:bg-slate-600'
      } ${disabled ? 'opacity-50 cursor-not-allowed' : ''}`}
    >
      <span
        className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition-transform ${
          checked ? 'translate-x-5' : 'translate-x-0'
        }`}
      />
    </button>
  </div>
);

const StatusBadge = ({ status }) => {
  if (!status) return null;
  const { type, message } = status;
  const styles = {
    success: 'bg-green-50 text-green-800 dark:bg-green-900/30 dark:text-green-300 border-green-200 dark:border-green-800',
    error: 'bg-red-50 text-red-800 dark:bg-red-900/30 dark:text-red-300 border-red-200 dark:border-red-800',
    loading: 'bg-blue-50 text-blue-800 dark:bg-blue-900/30 dark:text-blue-300 border-blue-200 dark:border-blue-800',
  };
  return (
    <div className={`mt-2 px-3 py-2 text-xs rounded-lg border ${styles[type] || styles.loading}`}>
      {message}
    </div>
  );
};

export default function PrivacySettings({ getAuthHeaders }) {
  const [cacheOptIn, setCacheOptIn] = useState(true);
  const [loadingSettings, setLoadingSettings] = useState(true);
  const [cacheStatus, setCacheStatus] = useState(null);
  const [exportStatus, setExportStatus] = useState(null);
  const [deleteStatus, setDeleteStatus] = useState(null);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);
  const [deleteLoading, setDeleteLoading] = useState(false);

  const [sessions, setSessions] = useState([]);
  const [sessionsLoading, setSessionsLoading] = useState(true);

  const headers = useCallback(() => ({
    'Content-Type': 'application/json',
    ...(getAuthHeaders ? getAuthHeaders() : {}),
  }), [getAuthHeaders]);

  // Fetch current privacy settings on mount
  useEffect(() => {
    const load = async () => {
      try {
        const res = await fetch(`${API_BASE_URL}/user/subscription`, { headers: headers() });
        if (res.ok) {
          // Attempt to read cache pref if endpoint returns it
          // (falls back to localStorage if not available)
        }
      } catch (e) {
        // ignore
      }
      const stored = localStorage.getItem('aegis_cache_opt_in');
      if (stored !== null) setCacheOptIn(stored === 'true');
      setLoadingSettings(false);
    };
    load();
  }, [headers]);

  const fetchSessions = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE_URL}/auth/sessions`, { headers: headers() });
      if (res.ok) {
        const data = await res.json();
        setSessions(data.sessions || []);
      }
    } catch (e) {
      console.error('Failed to fetch sessions', e);
    } finally {
      setSessionsLoading(false);
    }
  }, [headers]);

  useEffect(() => {
    fetchSessions();
  }, [fetchSessions]);

  const handleRevokeSession = async (familyId) => {
    try {
      const res = await fetch(`${API_BASE_URL}/auth/sessions/${familyId}`, {
        method: 'DELETE',
        headers: headers(),
      });
      if (res.ok) {
        fetchSessions();
      } else {
        alert('Failed to revoke session');
      }
    } catch (e) {
      console.error(e);
      alert('Failed to revoke session');
    }
  };

  // Toggle prompt cache opt-in
  const handleCacheToggle = async (value) => {
    setCacheOptIn(value);
    localStorage.setItem('aegis_cache_opt_in', String(value));
    setCacheStatus({ type: 'loading', message: 'Saving…' });
    try {
      const res = await fetch(`${API_BASE_URL}/user/privacy-settings`, {
        method: 'POST',
        headers: headers(),
        body: JSON.stringify({ prompt_cache_opt_in: value }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setCacheStatus({ type: 'success', message: value ? 'Prompt caching enabled.' : 'Prompt caching disabled — your data will not be reused.' });
    } catch (err) {
      setCacheStatus({ type: 'error', message: `Failed to save: ${err.message}` });
    }
    setTimeout(() => setCacheStatus(null), 4000);
  };

  // Download personal data export
  const handleDownload = async () => {
    setExportStatus({ type: 'loading', message: 'Preparing your data export…' });
    try {
      const res = await fetch(`${API_BASE_URL}/user/export`, { headers: headers() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `aegis-data-export-${Date.now()}.json`;
      a.click();
      URL.revokeObjectURL(url);
      setExportStatus({ type: 'success', message: 'Export downloaded successfully.' });
    } catch (err) {
      setExportStatus({ type: 'error', message: `Export failed: ${err.message}` });
    }
    setTimeout(() => setExportStatus(null), 5000);
  };

  // Delete account
  const handleDelete = async () => {
    setDeleteLoading(true);
    setDeleteStatus({ type: 'loading', message: 'Permanently deleting your account…' });
    try {
      const res = await fetch(`${API_BASE_URL}/user/delete`, {
        method: 'DELETE',
        headers: headers(),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setDeleteStatus({ type: 'success', message: 'Account deleted. You will be logged out shortly.' });
      // Trigger logout after 2 seconds
      setTimeout(() => {
        localStorage.clear();
        window.location.href = '/';
      }, 2000);
    } catch (err) {
      setDeleteLoading(false);
      setDeleteStatus({ type: 'error', message: `Deletion failed: ${err.message}` });
      setShowDeleteConfirm(false);
    }
  };

  return (
    <div className="max-w-2xl mx-auto px-6 py-10 font-sans">
      <header className="mb-8">
        <p className="text-sm text-indigo-600 dark:text-indigo-400 font-medium uppercase tracking-wider mb-1">
          Account · Privacy
        </p>
        <h1 className="text-3xl font-bold text-slate-900 dark:text-white">Privacy Settings</h1>
        <p className="mt-2 text-slate-500 dark:text-slate-400 text-sm">
          Manage how Aegis OS uses your data. Changes take effect immediately.
        </p>
      </header>

      {/* Prompt cache opt-in */}
      <section className="mb-8">
        <h2 className="text-base font-semibold text-slate-900 dark:text-white mb-3">
          Data Processing Preferences
        </h2>
        {loadingSettings ? (
          <div className="h-16 bg-slate-100 dark:bg-slate-800 rounded-xl animate-pulse" />
        ) : (
          <>
            <Toggle
              id="privacy-cache-toggle"
              checked={cacheOptIn}
              onChange={handleCacheToggle}
              label="Prompt Cache Opt-In"
              description="Allow Aegis OS to cache your prompts for faster responses and to improve service quality. Disable this to prevent your prompt data from being stored or semantically reused. (GDPR Art. 7 — Consent)"
            />
            <StatusBadge status={cacheStatus} />
          </>
        )}
      </section>

      {/* Active Sessions */}
      <section className="mb-8">
        <h2 className="text-base font-semibold text-slate-900 dark:text-white mb-3">
          Active Sessions
        </h2>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">
          Manage your active sessions across all devices. Revoking a session will immediately sign out that device.
        </p>
        <div className="space-y-3">
          {sessionsLoading ? (
            <div className="h-16 bg-slate-100 dark:bg-slate-800 rounded-xl animate-pulse" />
          ) : sessions.length === 0 ? (
            <p className="text-sm text-slate-500 dark:text-slate-400">No active sessions found.</p>
          ) : (
            sessions.map((session) => (
              <div key={session.family_id} className="p-4 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 flex items-center justify-between gap-4">
                <div>
                  <p className="text-sm font-medium text-slate-900 dark:text-white">
                    {session.device_hint}
                  </p>
                  <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                    Started: {new Date(parseFloat(session.issued_at) * 1000).toLocaleString()}
                  </p>
                </div>
                <button
                  onClick={() => handleRevokeSession(session.family_id)}
                  className="shrink-0 px-3 py-1.5 text-xs rounded-lg border border-red-200 dark:border-red-800 text-red-700 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/30 transition"
                >
                  Revoke
                </button>
              </div>
            ))
          )}
        </div>
      </section>

      {/* Data portability */}
      <section className="mb-8">
        <h2 className="text-base font-semibold text-slate-900 dark:text-white mb-3">
          Your Data Rights
        </h2>
        <div className="space-y-3">
          <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900">
            <div className="flex items-start justify-between gap-4">
              <div>
                <p className="text-sm font-medium text-slate-900 dark:text-white">Download Your Data</p>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                  Export a JSON archive of all data associated with your account, including prompt history and
                  feedback. (GDPR Art. 15 &amp; 20 — Access &amp; Portability)
                </p>
              </div>
              <button
                id="privacy-download-btn"
                onClick={handleDownload}
                className="shrink-0 px-4 py-2 text-sm rounded-lg bg-slate-100 hover:bg-slate-200 dark:bg-slate-800 dark:hover:bg-slate-700 text-slate-800 dark:text-slate-100 font-medium transition"
              >
                Download
              </button>
            </div>
            <StatusBadge status={exportStatus} />
          </div>
        </div>
      </section>

      {/* Account deletion */}
      <section>
        <h2 className="text-base font-semibold text-slate-900 dark:text-white mb-3">
          Danger Zone
        </h2>
        <div className="p-4 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/10">
          <div className="flex items-start justify-between gap-4">
            <div>
              <p className="text-sm font-semibold text-red-800 dark:text-red-300">Delete My Account</p>
              <p className="text-xs text-red-700 dark:text-red-400 mt-0.5">
                Permanently delete your account and all associated data, including prompt history and billing
                records. Prompt content will be anonymised to{' '}
                <code className="font-mono bg-red-100 dark:bg-red-900 px-1 rounded">[REDACTED PER GDPR ART. 17]</code>{' '}
                before deletion. This action cannot be undone.
              </p>
            </div>
            {!showDeleteConfirm ? (
              <button
                id="privacy-delete-btn"
                onClick={() => setShowDeleteConfirm(true)}
                className="shrink-0 px-4 py-2 text-sm rounded-lg bg-red-600 hover:bg-red-700 text-white font-medium transition"
              >
                Delete Account
              </button>
            ) : (
              <div className="shrink-0 flex flex-col gap-2 items-end">
                <p className="text-xs font-semibold text-red-700 dark:text-red-400">
                  Are you absolutely sure?
                </p>
                <div className="flex gap-2">
                  <button
                    id="privacy-delete-cancel-btn"
                    onClick={() => setShowDeleteConfirm(false)}
                    className="px-3 py-1.5 text-xs rounded-lg border border-slate-300 dark:border-slate-600 text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800 transition"
                  >
                    Cancel
                  </button>
                  <button
                    id="privacy-delete-confirm-btn"
                    onClick={handleDelete}
                    disabled={deleteLoading}
                    className="px-3 py-1.5 text-xs rounded-lg bg-red-700 hover:bg-red-800 text-white font-semibold transition disabled:opacity-60"
                  >
                    {deleteLoading ? 'Deleting…' : 'Yes, Delete Forever'}
                  </button>
                </div>
              </div>
            )}
          </div>
          <StatusBadge status={deleteStatus} />
        </div>
      </section>

      <footer className="mt-10 text-xs text-slate-400 dark:text-slate-500 space-y-1">
        <p>
          <a href="/privacy" className="underline hover:text-indigo-500">Privacy Policy</a>
          {' · '}
          <a href="/terms" className="underline hover:text-indigo-500">Terms of Service</a>
          {' · '}
          <a href="/cookies" className="underline hover:text-indigo-500">Cookie Policy</a>
        </p>
        <p>
          For DSAR requests, email{' '}
          <a href="mailto:dpo@aegisos.ai" className="underline hover:text-indigo-500">dpo@aegisos.ai</a>
        </p>
      </footer>
    </div>
  );
}
