/**
 * src/killSwitch.js — Remote Kill Switch Poller
 * ===============================================
 * Polls the backend for a runtime policy that can remotely disable:
 *   - Specific features (unstable_feature_ids)
 *   - Compromised providers (disabled_providers)
 *   - Experiments (disabled_experiments)
 *   - Unsafe endpoints
 *   - The entire extension (kill_all: true)
 *
 * USAGE (background.js):
 *   import { killSwitch } from './killSwitch.js';
 *   killSwitch.start(apiBaseUrl, getToken);
 *
 * Kill-switch is integrated with capabilities.js — revokes affected capabilities.
 * Active SSE streams are given DRAIN_WINDOW_MS to complete before revocation.
 */

import { capabilities } from './capabilities.js';

// ── Constants ─────────────────────────────────────────────────────────────────
const POLL_INTERVAL_MS   = 5 * 60 * 1000;   // 5 minutes
const DRAIN_WINDOW_MS    = 10_000;            // 10s grace period
const POLICY_CACHE_KEY   = 'pi_policy_cache';
const POLICY_ENDPOINT    = '/extension/runtime-policy';

// ── Capability → feature flag mapping ─────────────────────────────────────────
const FEATURE_TO_CAPABILITY = {
  telemetry:      'telemetry',
  swarm:          'swarmExecution',
  github_auth:    'githubAuth',
  workspace_index:'workspaceIndex',
  remote_exec:    'remoteExecution',
};

// ── Kill Switch ───────────────────────────────────────────────────────────────

class KillSwitch {
  _apiBaseUrl = '';
  _getToken   = null;
  _timer      = null;
  _lastPolicy = null;

  /**
   * Start polling for runtime policy.
   * @param {string} apiBaseUrl
   * @param {() => Promise<string|null>} getToken
   */
  start(apiBaseUrl, getToken) {
    this._apiBaseUrl = apiBaseUrl;
    this._getToken   = getToken;
    // Load cached policy immediately on start
    this._loadCachedPolicy().then(() => this._applyCurrentPolicy());
    // Poll every 5 minutes
    this._timer = setInterval(() => this._poll(), POLL_INTERVAL_MS);
    // Initial fetch with a short delay to not block startup
    setTimeout(() => this._poll(), 5_000);
  }

  stop() {
    if (this._timer !== null) {
      clearInterval(this._timer);
      this._timer = null;
    }
  }

  /** @returns {object|null} Last known policy */
  get policy() { return this._lastPolicy; }

  // ── Private ─────────────────────────────────────────────────────────────────

  async _poll() {
    try {
      const token = this._getToken ? await this._getToken() : null;
      const headers = token ? { Authorization: `Bearer ${token}` } : {};
      const res = await fetch(`${this._apiBaseUrl}${POLICY_ENDPOINT}`, {
        headers,
        signal: AbortSignal.timeout(10_000),
      });
      if (!res.ok) {
        console.warn(`[KillSwitch] Policy fetch returned ${res.status}`);
        return;
      }
      const policy = await res.json();
      await this._persistPolicy(policy);
      this._lastPolicy = policy;
      await this._applyPolicy(policy);
    } catch (err) {
      console.warn('[KillSwitch] Policy poll failed:', err.message);
      // Continue using cached policy — do NOT crash on connectivity issues
    }
  }

  async _applyPolicy(policy) {
    if (!policy) return;

    // Hard kill — disable the entire extension
    if (policy.kill_all === true) {
      console.error('[KillSwitch] kill_all=true received — revoking all optional capabilities');
      await capabilities.revokeMany(
        ['telemetry', 'swarmExecution', 'githubAuth', 'workspaceIndex', 'remoteExecution'],
        'killSwitch:kill_all'
      );
      return;
    }

    // Feature-level disabling
    const toRevoke = [];
    for (const featureId of (policy.disabled_features ?? [])) {
      const capId = FEATURE_TO_CAPABILITY[featureId];
      if (capId && capabilities.isGranted(capId)) {
        toRevoke.push(capId);
      }
    }

    if (toRevoke.length > 0) {
      console.warn('[KillSwitch] Revoking capabilities after drain window:', toRevoke);
      await new Promise(r => setTimeout(r, DRAIN_WINDOW_MS));
      await capabilities.revokeMany(toRevoke, 'killSwitch');
    }
  }

  async _applyCurrentPolicy() {
    if (this._lastPolicy) {
      await this._applyPolicy(this._lastPolicy);
    }
  }

  async _loadCachedPolicy() {
    try {
      const result = await new Promise(resolve =>
        chrome.storage.local.get(POLICY_CACHE_KEY, r => resolve(r || {}))
      );
      if (result[POLICY_CACHE_KEY]) {
        this._lastPolicy = result[POLICY_CACHE_KEY];
      }
    } catch { /* best-effort */ }
  }

  async _persistPolicy(policy) {
    try {
      await new Promise(resolve =>
        chrome.storage.local.set({ [POLICY_CACHE_KEY]: policy }, resolve)
      );
    } catch { /* best-effort */ }
  }
}

// ── Singleton ─────────────────────────────────────────────────────────────────
export const killSwitch = new KillSwitch();
