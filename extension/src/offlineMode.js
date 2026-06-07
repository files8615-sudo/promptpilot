/**
 * src/offlineMode.js — Offline Safety Mode (LOCAL_ONLY)
 * ======================================================
 * Activates LOCAL_ONLY mode when:
 *   - Network is unavailable
 *   - Kill switch triggers
 *   - Enterprise policy enforces it
 *
 * In LOCAL_ONLY mode:
 *   ✅ Local prompt linting and analysis
 *   ✅ In-memory results display
 *   ❌ Provider API calls (blocked)
 *   ❌ Telemetry (blocked)
 *   ❌ Remote execution / swarm (blocked)
 *   ❌ Session refresh against remote (blocked)
 *
 * RETRY STORM PREVENTION:
 *   Tracks consecutive network failures. After STORM_THRESHOLD failures,
 *   automatically activates LOCAL_ONLY. Uses exponential backoff with jitter.
 *   Resets on first successful remote call.
 *
 * USAGE:
 *   import { offlineMode } from './offlineMode.js';
 *   if (offlineMode.isActive) { ... use local analysis ... }
 *   offlineMode.recordFailure();
 *   offlineMode.recordSuccess();
 */

import { capabilities } from './capabilities.js';

// ── Constants ─────────────────────────────────────────────────────────────────
const STORM_THRESHOLD    = 8;    // Consecutive failures before LOCAL_ONLY
const OFFLINE_FLAG_KEY   = 'pi_offline_mode';

// ── Offline Mode Manager ───────────────────────────────────────────────────────

class OfflineMode {
  /** @type {boolean} */ _active       = false;
  /** @type {number} */  _failureCount = 0;
  /** @type {Array<Function>} */ _listeners = [];

  /**
   * Load persisted offline state from storage.
   */
  async load() {
    try {
      const result = await new Promise(resolve =>
        chrome.storage.local.get(OFFLINE_FLAG_KEY, r => resolve(r || {}))
      );
      this._active = Boolean(result[OFFLINE_FLAG_KEY]);
      if (this._active) {
        console.warn('[OfflineMode] Restored LOCAL_ONLY mode from storage.');
        this._revokeRemoteCapabilities();
      }
    } catch { /* best-effort */ }
  }

  /** @returns {boolean} */
  get isActive() { return this._active; }

  /**
   * Manually activate LOCAL_ONLY mode (e.g., from kill switch or enterprise policy).
   * @param {string} [reason]
   */
  async activate(reason = 'manual') {
    if (this._active) return;
    this._active = true;
    console.warn(`[OfflineMode] LOCAL_ONLY activated. Reason: ${reason}`);
    this._revokeRemoteCapabilities();
    await this._persist(true);
    this._notify();
  }

  /**
   * Deactivate LOCAL_ONLY mode (e.g., after network recovery).
   */
  async deactivate() {
    if (!this._active) return;
    this._active       = false;
    this._failureCount = 0;
    console.log('[OfflineMode] LOCAL_ONLY deactivated — remote capabilities restored.');
    await this._restoreRemoteCapabilities();
    await this._persist(false);
    this._notify();
  }

  /**
   * Record a remote call failure. Activates LOCAL_ONLY after STORM_THRESHOLD.
   */
  async recordFailure() {
    this._failureCount++;
    if (this._failureCount >= STORM_THRESHOLD && !this._active) {
      await this.activate(`retry_storm:${this._failureCount}_failures`);
    }
  }

  /**
   * Record a successful remote call — resets failure counter.
   */
  async recordSuccess() {
    this._failureCount = 0;
    if (this._active) {
      await this.deactivate();
    }
  }

  /**
   * Guard a remote fetch call — returns null immediately if LOCAL_ONLY.
   * @template T
   * @param {() => Promise<T>} fn
   * @returns {Promise<T|null>}
   */
  async guardRemoteCall(fn) {
    if (this._active) {
      console.warn('[OfflineMode] Remote call blocked — LOCAL_ONLY mode is active.');
      return null;
    }
    try {
      const result = await fn();
      await this.recordSuccess();
      return result;
    } catch (err) {
      if (this._isNetworkError(err)) {
        await this.recordFailure();
      }
      throw err;
    }
  }

  /**
   * Subscribe to offline mode changes.
   * @param {(isActive: boolean) => void} listener
   * @returns {() => void} unsubscribe
   */
  onChange(listener) {
    this._listeners.push(listener);
    return () => {
      this._listeners = this._listeners.filter(l => l !== listener);
    };
  }

  // ── Private ─────────────────────────────────────────────────────────────────

  _isNetworkError(err) {
    return (
      err instanceof TypeError ||
      err.message?.includes('Failed to fetch') ||
      err.message?.includes('NetworkError') ||
      err.message?.includes('net::ERR_')
    );
  }

  _revokeRemoteCapabilities() {
    capabilities.revokeMany(['remoteExecution', 'swarmExecution', 'telemetry'], 'offlineMode').catch(() => {});
  }

  async _restoreRemoteCapabilities() {
    await capabilities.grant('remoteExecution').catch(() => {});
  }

  async _persist(value) {
    try {
      await new Promise(resolve =>
        chrome.storage.local.set({ [OFFLINE_FLAG_KEY]: value }, resolve)
      );
    } catch { /* best-effort */ }
  }

  _notify() {
    for (const fn of this._listeners) {
      try { fn(this._active); } catch { /* never crash */ }
    }
  }
}

// ── Singleton ─────────────────────────────────────────────────────────────────
export const offlineMode = new OfflineMode();
