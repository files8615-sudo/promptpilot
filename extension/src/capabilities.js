/**
 * src/capabilities.js — Feature-Scoped Capability Registry
 * ===========================================================
 * Isolates Chrome permissions into named capabilities that can be:
 *   - Dynamically granted / revoked at runtime
 *   - Disabled by kill switch or enterprise policy
 *   - Scoped to specific operational contexts
 *
 * USAGE:
 *   import { capabilities } from './capabilities.js';
 *   if (capabilities.isGranted('telemetry')) { ... }
 *   capabilities.revoke('swarmExecution');
 */

const CAPS_STORAGE_KEY = 'pi_capabilities';

// ── Capability Definitions ───────────────────────────────────────────────────

/**
 * @typedef {{ id: string, granted: boolean, optional: boolean, description: string, revokedBy?: string }} Capability
 */
const DEFAULT_CAPABILITIES = {
  activeTab: {
    id: 'activeTab',
    granted: true,
    optional: false,
    description: 'Read the URL and title of the active tab for site detection.',
  },
  telemetry: {
    id: 'telemetry',
    granted: false,
    optional: true,
    description: 'Send anonymous usage data to improve the product.',
  },
  swarmExecution: {
    id: 'swarmExecution',
    granted: false,
    optional: true,
    description: 'Execute multi-agent swarm runs against the backend.',
  },
  githubAuth: {
    id: 'githubAuth',
    granted: false,
    optional: true,
    description: 'Authenticate with GitHub for repository-aware prompt optimization.',
  },
  workspaceIndex: {
    id: 'workspaceIndex',
    granted: false,
    optional: true,
    description: 'Index workspace files for context-aware prompt enhancement.',
  },
  remoteExecution: {
    id: 'remoteExecution',
    granted: true,
    optional: false,
    description: 'Send prompts to the configured backend API for analysis.',
  },
};

// ── Capability Registry ────────────────────────────────────────────────────────

class CapabilityRegistry {
  /** @type {Record<string, Capability>} */
  _caps = JSON.parse(JSON.stringify(DEFAULT_CAPABILITIES));

  /** @type {Array<(caps: Record<string, Capability>) => void>} */
  _listeners = [];

  /**
   * Load persisted capability overrides from storage.
   */
  async load() {
    try {
      const result = await new Promise(resolve =>
        chrome.storage.local.get(CAPS_STORAGE_KEY, r => resolve(r || {}))
      );
      const stored = result[CAPS_STORAGE_KEY];
      if (stored && typeof stored === 'object') {
        for (const [id, override] of Object.entries(stored)) {
          if (this._caps[id]) {
            this._caps[id] = { ...this._caps[id], ...override };
          }
        }
      }
    } catch { /* best-effort */ }
  }

  /**
   * Check if a capability is currently granted.
   * Non-optional (core) capabilities are always granted unless kill-switched.
   * @param {string} id
   * @returns {boolean}
   */
  isGranted(id) {
    return Boolean(this._caps[id]?.granted);
  }

  /**
   * Grant a capability.
   * @param {string} id
   */
  async grant(id) {
    if (!this._caps[id]) {
      console.warn(`[Capabilities] Unknown capability: ${id}`);
      return;
    }
    this._caps[id] = { ...this._caps[id], granted: true, revokedBy: undefined };
    await this._persist();
    this._notify();
  }

  /**
   * Revoke a capability. Non-optional capabilities cannot be revoked by users.
   * @param {string} id
   * @param {string} [revokedBy] - reason / source of revocation
   */
  async revoke(id, revokedBy = 'user') {
    if (!this._caps[id]) return;
    if (!this._caps[id].optional && revokedBy === 'user') {
      console.warn(`[Capabilities] Cannot revoke non-optional capability: ${id}`);
      return;
    }
    this._caps[id] = { ...this._caps[id], granted: false, revokedBy };
    await this._persist();
    this._notify();
  }

  /**
   * Bulk-revoke capabilities by kill switch or enterprise policy.
   * @param {string[]} ids
   * @param {string} revokedBy
   */
  async revokeMany(ids, revokedBy = 'killSwitch') {
    for (const id of ids) {
      if (this._caps[id]) {
        this._caps[id] = { ...this._caps[id], granted: false, revokedBy };
      }
    }
    await this._persist();
    this._notify();
  }

  /**
   * Get a copy of all current capabilities.
   * @returns {Record<string, Capability>}
   */
  getAll() {
    return JSON.parse(JSON.stringify(this._caps));
  }

  /**
   * Subscribe to capability changes.
   * @param {(caps: Record<string, Capability>) => void} listener
   * @returns {() => void} unsubscribe
   */
  onChange(listener) {
    this._listeners.push(listener);
    return () => {
      this._listeners = this._listeners.filter(l => l !== listener);
    };
  }

  async _persist() {
    try {
      await new Promise(resolve =>
        chrome.storage.local.set({ [CAPS_STORAGE_KEY]: this._caps }, resolve)
      );
    } catch { /* best-effort */ }
  }

  _notify() {
    const snap = this.getAll();
    for (const fn of this._listeners) {
      try { fn(snap); } catch { /* never crash */ }
    }
  }
}

// ── Singleton ─────────────────────────────────────────────────────────────────
export const capabilities = new CapabilityRegistry();
