/**
 * src/authBroker.js — Enterprise Auth FSM Broker
 * ================================================
 * Implements a stateful Auth FSM with:
 *   - Refresh mutex (prevents parallel refresh races / logout storms)
 *   - Refresh deduplication (queued callers get the same result)
 *   - TTL cache with 60s safety buffer
 *   - Stale token invalidation (not on 401, but at TTL boundary)
 *   - Retry backoff (300ms → 600ms → 1200ms → max 30s)
 *   - Explicit state machine: UNAUTHENTICATED → RESTORING → AUTHENTICATED → REFRESHING → EXPIRED → FAILED
 *
 * USAGE (background.js):
 *   import { authBroker } from './authBroker.js';
 *   const token = await authBroker.getToken();
 *
 * USAGE (popup store):
 *   import { authBroker } from './authBroker.js';
 *   authBroker.onStateChange(state => useStore.setState({ authFsmState: state }));
 */

import { supabase } from './auth.js';
import { encryptObject, decryptObject } from './crypto.js';
import { storageGet, storageSet, storageRemove } from './browser.js';

// ── FSM State Enum ────────────────────────────────────────────────────────────
export const AuthState = Object.freeze({
  UNAUTHENTICATED: 'UNAUTHENTICATED',
  RESTORING:       'RESTORING',
  AUTHENTICATED:   'AUTHENTICATED',
  REFRESHING:      'REFRESHING',
  EXPIRED:         'EXPIRED',
  FAILED:          'FAILED',
  SESSION_CORRUPTED: 'SESSION_CORRUPTED',
});

// ── Constants ─────────────────────────────────────────────────────────────────
const SESSION_BLOB_KEY    = 'pi_session_blob';
const TOKEN_TTL_BUFFER_MS = 60_000;       // Refresh 60s before expiry
const RETRY_BASE_MS       = 300;
const RETRY_MAX_MS        = 30_000;
const MAX_RETRIES         = 8;

// ── Auth FSM Broker Class ─────────────────────────────────────────────────────
class AuthFSMBroker {
  /** @type {string} */             _state          = AuthState.UNAUTHENTICATED;
  /** @type {string|null} */        _accessToken    = null;
  /** @type {number|null} */        _expiresAt      = null; // unix ms
  /** @type {Promise<string|null>|null} */ _refreshInFlight = null;
  /** @type {Array<Function>} */    _stateListeners = [];
  /** @type {number} */             _retryCount     = 0;

  // ── Public API ──────────────────────────────────────────────────────────────

  /**
   * Get a valid access token, refreshing if near expiry.
   * All callers share the same in-flight refresh (deduplication).
   * @returns {Promise<string|null>}
   */
  async getToken() {
    if (this._state === AuthState.AUTHENTICATED && this._tokenStillValid()) {
      return this._accessToken;
    }
    if (this._state === AuthState.REFRESHING && this._refreshInFlight) {
      return this._refreshInFlight;
    }
    if (this._state === AuthState.FAILED || this._state === AuthState.EXPIRED) {
      return null;
    }
    return this._refresh();
  }

  /**
   * Restore a persisted session from encrypted chrome.storage.local on startup.
   * This is the RESTORING phase of the FSM.
   * @returns {Promise<boolean>} true if session was successfully restored
   */
  async restoreSession() {
    if (this._state !== AuthState.UNAUTHENTICATED) return false;
    this._transition(AuthState.RESTORING);
    try {
      const result = await storageGet([SESSION_BLOB_KEY]);
      const blob = result?.[SESSION_BLOB_KEY];
      if (!blob) {
        this._transition(AuthState.UNAUTHENTICATED);
        return false;
      }
      const session = await decryptObject(blob);
      if (!session?.access_token) {
        await storageRemove([SESSION_BLOB_KEY]);
        this._transition(AuthState.UNAUTHENTICATED);
        return false;
      }
      // Check if the persisted token is still valid enough to use
      const expiresAt = (session.expires_at ?? 0) * 1000;
      if (Date.now() >= expiresAt - TOKEN_TTL_BUFFER_MS) {
        // Expired or near-expiry — attempt refresh immediately
        await this._setSession(session);
        return this._refresh().then(t => Boolean(t));
      }
      await this._setSession(session);
      this._transition(AuthState.AUTHENTICATED);
      return true;
    } catch (err) {
      console.error('[AuthBroker] restoreSession failed:', err);
      if (err.name === 'DataCloneError' || err.name === 'QuotaExceededError' || err instanceof SyntaxError || err.message?.includes('Unsupported crypto envelope')) {
        console.warn('[AuthBroker] Session corruption detected. Wiping storage.');
        this._transition(AuthState.SESSION_CORRUPTED);
        await this.clearSession();
        return false;
      }
      this._transition(AuthState.FAILED);
      return false;
    }
  }

  /**
   * Set a fresh session after sign-in / sign-up.
   * @param {object} session — Supabase session object
   */
  async setSession(session) {
    await this._setSession(session);
    this._transition(AuthState.AUTHENTICATED);
    this._retryCount = 0;
  }

  /**
   * Invalidate the session and clear storage.
   */
  async clearSession() {
    this._accessToken = null;
    this._expiresAt   = null;
    this._transition(AuthState.UNAUTHENTICATED);
    await storageRemove([SESSION_BLOB_KEY]).catch(() => {});
    if (supabase) await supabase.auth.signOut().catch(() => {});
  }

  /** @returns {string} Current FSM state */
  get state() { return this._state; }

  /** @returns {boolean} */
  get isAuthenticated() { return this._state === AuthState.AUTHENTICATED; }

  /**
   * Subscribe to FSM state changes.
   * @param {(state: string) => void} listener
   * @returns {() => void} Unsubscribe function
   */
  onStateChange(listener) {
    this._stateListeners.push(listener);
    return () => {
      this._stateListeners = this._stateListeners.filter(l => l !== listener);
    };
  }

  // ── Private ─────────────────────────────────────────────────────────────────

  _tokenStillValid() {
    return this._expiresAt !== null && Date.now() < this._expiresAt - TOKEN_TTL_BUFFER_MS;
  }

  _transition(newState) {
    if (this._state === newState) return;
    const prev = this._state;
    this._state = newState;
    console.log(`[AuthBroker] ${prev} → ${newState}`);
    for (const fn of this._stateListeners) {
      try { fn(newState, prev); } catch { /* never crash */ }
    }
    // Persist FSM state to session storage for background recovery
    this._persistFsmState(newState);
  }

  async _persistFsmState(state) {
    try {
      if (chrome?.storage?.session) {
        await chrome.storage.session.set({ pi_auth_state: state });
      }
    } catch { /* ignore — session storage may not be available */ }
  }

  /**
   * Core refresh logic — deduplicated and mutex-protected.
   * @returns {Promise<string|null>}
   */
  _refresh() {
    if (this._refreshInFlight) return this._refreshInFlight;

    this._transition(AuthState.REFRESHING);
    this._refreshInFlight = this._doRefresh().finally(() => {
      this._refreshInFlight = null;
    });
    return this._refreshInFlight;
  }

  async _doRefresh() {
    let lastError;
    for (let attempt = 0; attempt <= MAX_RETRIES; attempt++) {
      try {
        if (!supabase) throw new Error('Supabase not configured');
        const { data, error } = await supabase.auth.refreshSession();
        if (error) throw error;
        if (!data?.session) throw new Error('No session returned');
        await this._setSession(data.session);
        this._transition(AuthState.AUTHENTICATED);
        this._retryCount = 0;
        return this._accessToken;
      } catch (err) {
        lastError = err;
        this._retryCount++;
        const backoff = Math.min(RETRY_BASE_MS * 2 ** attempt + Math.random() * 200, RETRY_MAX_MS);
        if (attempt < MAX_RETRIES) {
          console.warn(`[AuthBroker] Refresh attempt ${attempt + 1} failed — retrying in ${Math.round(backoff)}ms`);
          await new Promise(r => setTimeout(r, backoff));
        }
      }
    }
    console.error('[AuthBroker] All refresh attempts exhausted:', lastError?.message);
    this._transition(AuthState.FAILED);
    return null;
  }

  async _setSession(session) {
    this._accessToken = session.access_token;
    this._expiresAt   = (session.expires_at ?? 0) * 1000;
    // Persist encrypted blob to survive service worker restart
    try {
      const blob = await encryptObject({ ...session });
      await storageSet({ [SESSION_BLOB_KEY]: blob });
    } catch (err) {
      console.warn('[AuthBroker] Failed to persist session blob:', err.message);
    }
    // Also write plain token for background.js fast-path
    try {
      await chrome.storage.local.set({ pi_access_token: this._accessToken });
    } catch { /* ignore */ }
  }
}

// ── Singleton ─────────────────────────────────────────────────────────────────
export const authBroker = new AuthFSMBroker();
