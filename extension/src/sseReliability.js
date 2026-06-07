/**
 * src/sseReliability.js — SSE Cursor Persistence & Reconnect
 * ===========================================================
 * Persists the SSE cursor (last_event_id, cursor_timestamp) in
 * chrome.storage.session so it:
 *   - Survives service worker restarts within a browser session
 *   - Is automatically cleared when the browser closes (unlike local storage)
 *   - Can be used to resume SSE streams with Last-Event-ID
 *
 * Also persists active job state so jobs can be recovered after restart.
 *
 * USAGE (background.js):
 *   import { sseCursor } from './sseReliability.js';
 *   sseCursor.save(jobId, tabId, lastEventId);
 *   const cursor = await sseCursor.restore();
 *   // Then add 'Last-Event-ID': cursor.last_event_id to SSE request headers
 */

// ── Storage Keys ──────────────────────────────────────────────────────────────
const SSE_CURSOR_KEY = 'pi_sse_cursor';
const ACTIVE_JOB_KEY = 'pi_active_job';

// ── Session Storage Helpers ───────────────────────────────────────────────────

function sessionGet(key) {
  return new Promise((resolve) => {
    if (chrome?.storage?.session) {
      chrome.storage.session.get(key, r => resolve(r || {}));
    } else {
      // Firefox MV2 fallback — use sessionStorage
      try {
        const val = sessionStorage.getItem(key);
        resolve(val ? { [key]: JSON.parse(val) } : {});
      } catch {
        resolve({});
      }
    }
  });
}

function sessionSet(items) {
  return new Promise((resolve) => {
    if (chrome?.storage?.session) {
      chrome.storage.session.set(items, resolve);
    } else {
      try {
        for (const [k, v] of Object.entries(items)) {
          sessionStorage.setItem(k, JSON.stringify(v));
        }
      } catch { /* ignore */ }
      resolve();
    }
  });
}

function sessionRemove(keys) {
  return new Promise((resolve) => {
    if (chrome?.storage?.session) {
      chrome.storage.session.remove(keys, resolve);
    } else {
      try {
        for (const k of keys) sessionStorage.removeItem(k);
      } catch { /* ignore */ }
      resolve();
    }
  });
}

// ── SSE Cursor Manager ────────────────────────────────────────────────────────

class SSECursor {
  /**
   * Save the SSE cursor for an active job.
   * @param {string} jobId
   * @param {number|null} tabId
   * @param {string|number} lastEventId
   * @param {number} [seq=0]
   */
  async save(jobId, tabId, lastEventId, seq = 0) {
    try {
      await sessionSet({
        [SSE_CURSOR_KEY]: {
          last_event_id:      String(lastEventId),
          seq:                seq,
          cursor_timestamp:   Date.now(),
          job_id:             jobId,
        },
        [ACTIVE_JOB_KEY]: {
          job_id:   jobId,
          tab_id:   tabId,
          state:    'streaming',
          saved_at: Date.now(),
        },
      });
    } catch { /* best-effort */ }
  }

  /**
   * Restore cursor from session storage.
   * @returns {Promise<{ last_event_id: string, cursor_timestamp: number, job_id: string }|null>}
   */
  async restoreCursor() {
    try {
      const result = await sessionGet(SSE_CURSOR_KEY);
      return result[SSE_CURSOR_KEY] ?? null;
    } catch {
      return null;
    }
  }

  /**
   * Restore the active job from session storage.
   * @returns {Promise<{ job_id: string, tab_id: number|null, state: string }|null>}
   */
  async restoreJob() {
    try {
      const result = await sessionGet(ACTIVE_JOB_KEY);
      return result[ACTIVE_JOB_KEY] ?? null;
    } catch {
      return null;
    }
  }

  /**
   * Clear the cursor and active job (called on job completion / stream success).
   */
  async clear() {
    try {
      await sessionRemove([SSE_CURSOR_KEY, ACTIVE_JOB_KEY]);
    } catch { /* best-effort */ }
  }

  /**
   * Build the Last-Event-ID header value for SSE reconnect.
   * Returns null if no cursor is saved (fresh start).
   * @returns {Promise<string|null>}
   */
  async getLastEventIdHeader() {
    const cursor = await this.restoreCursor();
    if (!cursor?.last_event_id || cursor.last_event_id === '-1') return null;
    return cursor.last_event_id;
  }
}

// ── Singleton ─────────────────────────────────────────────────────────────────
export const sseCursor = new SSECursor();
