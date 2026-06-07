/**
 * src/enterprisePolicy.js — Enterprise Browser Controls
 * =======================================================
 * Reads managed storage policies set by MDM / GPO and applies them
 * to the extension's capabilities and configuration.
 *
 * MANAGED POLICY KEYS:
 *   piApiEndpoint          (string)  — Force a specific API endpoint
 *   piTelemetryEnabled     (boolean) — If false, telemetry is always disabled
 *   piAllowedWorkspaces    (string[])— Workspace IDs the extension may index
 *   piKillAll              (boolean) — Emergency kill switch from IT
 *   piOfflineModeEnforced  (boolean) — Force LOCAL_ONLY mode
 *
 * AUDITABILITY:
 *   Every policy read is logged with a timestamp to chrome.storage.local
 *   under 'pi_policy_audit_log'. Retains last 50 entries.
 *
 * USAGE (background.js):
 *   import { enterprisePolicy } from './enterprisePolicy.js';
 *   await enterprisePolicy.load();
 *   const apiUrl = enterprisePolicy.get('piApiEndpoint') ?? defaultUrl;
 */

import { capabilities } from './capabilities.js';
import { offlineMode } from './offlineMode.js';

// ── Constants ─────────────────────────────────────────────────────────────────
const AUDIT_LOG_KEY    = 'pi_policy_audit_log';
const MAX_AUDIT_ENTRIES = 50;

// ── Enterprise Policy Reader ───────────────────────────────────────────────────

class EnterprisePolicyReader {
  /** @type {Record<string, unknown>} */
  _policies = {};

  /**
   * Load managed storage policies and apply them.
   * Call this once on onStartup and onInstalled.
   */
  async load() {
    try {
      if (!chrome?.storage?.managed) {
        // Managed storage not available (e.g., testing environment)
        return;
      }
      this._policies = await new Promise(resolve =>
        chrome.storage.managed.get(null, r => resolve(r || {}))
      );
      await this._audit('loaded', this._policies);
      await this._apply();
    } catch (err) {
      console.error('[EnterprisePolicy] Failed to load managed policies:', err.message);
    }
  }

  /**
   * Get a policy value by key.
   * @param {string} key
   * @returns {unknown}
   */
  get(key) {
    return this._policies[key] ?? null;
  }

  /**
   * Check whether a policy key is set and truthy.
   * @param {string} key
   * @returns {boolean}
   */
  isEnabled(key) {
    return Boolean(this._policies[key]);
  }

  /**
   * Listen for managed policy changes (MDM push).
   * Re-applies policies when they change.
   */
  watchChanges() {
    if (!chrome?.storage?.managed) return;
    chrome.storage.onChanged.addListener(async (changes, area) => {
      if (area !== 'managed') return;
      for (const [key, { newValue }] of Object.entries(changes)) {
        this._policies[key] = newValue;
      }
      await this._audit('changed', changes);
      await this._apply();
    });
  }

  // ── Private ─────────────────────────────────────────────────────────────────

  async _apply() {
    // piKillAll — emergency shutdown from IT admin
    if (this._policies.piKillAll === true) {
      console.error('[EnterprisePolicy] piKillAll=true — revoking all optional capabilities');
      await capabilities.revokeMany(
        ['telemetry', 'swarmExecution', 'githubAuth', 'workspaceIndex', 'remoteExecution'],
        'enterprisePolicy:piKillAll'
      );
    }

    // piTelemetryEnabled — admin-enforced telemetry disable
    if (this._policies.piTelemetryEnabled === false) {
      await capabilities.revoke('telemetry', 'enterprisePolicy:piTelemetryEnabled=false');
    }

    // piOfflineModeEnforced — force LOCAL_ONLY
    if (this._policies.piOfflineModeEnforced === true) {
      await offlineMode.activate('enterprisePolicy:piOfflineModeEnforced');
    }

    // piAllowedWorkspaces — if set and empty, revoke workspace indexing
    if (
      Array.isArray(this._policies.piAllowedWorkspaces) &&
      this._policies.piAllowedWorkspaces.length === 0
    ) {
      await capabilities.revoke('workspaceIndex', 'enterprisePolicy:piAllowedWorkspaces=[]');
    }
  }

  async _audit(event, data) {
    try {
      const result = await new Promise(resolve =>
        chrome.storage.local.get(AUDIT_LOG_KEY, r => resolve(r || {}))
      );
      const log = Array.isArray(result[AUDIT_LOG_KEY]) ? result[AUDIT_LOG_KEY] : [];
      log.unshift({
        ts: new Date().toISOString(),
        event,
        data: JSON.parse(JSON.stringify(data)),
      });
      if (log.length > MAX_AUDIT_ENTRIES) log.length = MAX_AUDIT_ENTRIES;
      await new Promise(resolve =>
        chrome.storage.local.set({ [AUDIT_LOG_KEY]: log }, resolve)
      );
    } catch { /* best-effort — audit must never crash the extension */ }
  }
}

// ── Singleton ─────────────────────────────────────────────────────────────────
export const enterprisePolicy = new EnterprisePolicyReader();
