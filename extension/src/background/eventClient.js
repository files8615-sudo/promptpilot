/**
 * Browser Extension — Background Event Client (Service Worker)
 * ==============================================================
 * First-class real-time client matching VS Code in resilience and recovery.
 *
 * RESPONSIBILITIES:
 *   1. Maintain persistent WebSocket to backend event gateway
 *   2. Persist last_event_id in chrome.storage.local (survives browser restart)
 *   3. On reconnect: send cursor → server replays missed events
 *   4. Apply idempotency: skip events already applied (event_id ≤ last_event_id)
 *   5. Broadcast received events to popup/content scripts via chrome.runtime.sendMessage
 *   6. Queue actions when offline; flush on reconnect
 *   7. Gap detection: if heartbeat missing > 2× interval, force resync
 *
 * COLD START FLOW:
 *   Extension opens
 *   → load last_event_id from chrome.storage.local
 *   → connect WS with ?last_event_id=...
 *   → server replays missed events
 *   → broadcast to popup UI
 *   → UI hydrates instantly
 *
 * OFFLINE FLOW:
 *   Network drops → mark state "stale" → queue local actions
 *   → reconnect → replay stream → flush queued actions → state "live"
 *
 * USAGE (from background.js):
 *   import { bgEventClient } from './eventClient';
 *   bgEventClient.start({ apiBaseUrl, getToken });
 *
 * UI Components listen via:
 *   chrome.runtime.onMessage.addListener((msg) => {
 *     if (msg.type === 'platform_event') handleEvent(msg.event);
 *   });
 */

// ── Types ──────────────────────────────────────────────────────────────────────

/** @typedef {{ event_id?: string, type: string, ts?: number, payload?: object, _catchup?: boolean }} PlatformEvent */

// ── Constants ─────────────────────────────────────────────────────────────────
const CURSOR_KEY             = 'bg_last_event_id';
const RECENT_EVENTS_KEY      = 'bg_recent_events';
const MAX_RECENT_EVENTS      = 30;

const PING_INTERVAL_MS       = 25_000;
const GAP_THRESHOLD_MS       = PING_INTERVAL_MS * 2 + 5_000;
const BASE_RECONNECT_MS      = 1_000;
const MAX_RECONNECT_MS       = 30_000;
const RECONNECT_JITTER_MS    = 500;
// Removed CATCHUP_BATCH


class BackgroundEventClient {
  /** @type {WebSocket|null} */          _ws                = null;
  /** @type {string} */                  _lastEventId       = '0-0';
  /** @type {string} */                  _apiBaseUrl        = '';
  /** @type {(() => Promise<string|null>)|null} */ _getToken = null;
  /** @type {boolean} */                 _stopped           = false;
  /** @type {number} */                  _reconnectAttempt  = 0;
  /** @type {ReturnType<typeof setTimeout>|null} */ _reconnectTimer = null;
  /** @type {ReturnType<typeof setInterval>|null} */ _pingTimer    = null;
  /** @type {ReturnType<typeof setInterval>|null} */ _gapTimer     = null;
  /** @type {number} */                  _lastHeartbeatMs   = 0;
  /** @type {number} */                  _expectedSeq       = 0;
  /** Offline action queue: flushed after reconnect replay completes */
  /** @type {Array<object>} */           _offlineQueue      = [];
  /** @type {'live'|'stale'|'offline'} */ _syncState       = 'offline';

  // ── Public ────────────────────────────────────────────────────────────────

  /**
   * Start the background event client.
   * @param {{ apiBaseUrl: string, getToken: () => Promise<string|null> }} cfg
   */
  async start(cfg) {
    this._apiBaseUrl = cfg.apiBaseUrl;
    this._getToken   = cfg.getToken;
    this._stopped    = false;

    // Restore cursor from persistent storage
    await this._loadCursor();

    await this._connect();
  }

  /** Stop the client (e.g. on uninstall). */
  stop() {
    this._stopped = true;
    this._clearAllTimers();
    this._closeWs();
  }

  /**
   * Queue an action to be sent to the backend when back online.
   * @param {object} action
   */
  queueAction(action) {
    this._offlineQueue.push({ ...action, _queued_at: Date.now() });
    if (this._offlineQueue.length > 500) {
      this._offlineQueue.shift(); // Enforce strict 500-item bound
    }
    this._broadcastToUI({ type: 'sync_state', state: 'stale', queued: this._offlineQueue.length });
  }

  // ── Private ───────────────────────────────────────────────────────────────

  async _loadCursor() {
    try {
      const result = await chrome.storage.local.get([CURSOR_KEY, RECENT_EVENTS_KEY]);
      const stored = result[CURSOR_KEY];
      if (stored && stored !== '0-0') {
        this._lastEventId = stored;
      }
    } catch {
      // best-effort
    }
  }

  async _saveCursor(id) {
    try {
      await chrome.storage.local.set({ [CURSOR_KEY]: id });
    } catch { /* best-effort */ }
  }

  async _saveRecentEvent(event) {
    try {
      const result = await chrome.storage.local.get([RECENT_EVENTS_KEY]);
      const recent = Array.isArray(result[RECENT_EVENTS_KEY]) ? result[RECENT_EVENTS_KEY] : [];
      recent.unshift(event);
      if (recent.length > MAX_RECENT_EVENTS) { recent.length = MAX_RECENT_EVENTS; }
      await chrome.storage.local.set({ [RECENT_EVENTS_KEY]: recent });
    } catch { /* best-effort */ }
  }

  async _connect() {
    if (this._stopped) { return; }

    const token = await this._getToken?.();
    if (!token) {
      // Schedule retry when token might become available
      this._scheduleReconnect();
      return;
    }

    const wsBase = this._apiBaseUrl
      .replace(/^https:\/\//, 'wss://')
      .replace(/^http:\/\//, 'ws://')
      .replace(/\/$/, '');

    // Cursor in URL → server replays missed events automatically
    const url = `${wsBase}/ws/events?last_event_id=${encodeURIComponent(this._lastEventId)}`;

    try {
      this._ws = new WebSocket(url, ['auth.bearer', `auth.token.${token}`]);
    } catch (err) {
      console.error('[BgEventClient] WebSocket creation failed:', err);
      this._scheduleReconnect();
      return;
    }

    this._ws.onopen = () => {
      console.log(`[BgEventClient] Connected (cursor=${this._lastEventId})`);
      this._reconnectAttempt = 0;
      this._lastHeartbeatMs  = Date.now();
      this._syncState        = 'live';
      this._startPing();
      this._startGapDetection();
      this._broadcastToUI({ type: 'sync_state', state: 'live' });
      // Note: server will replay missed events automatically (no need to request)
    };

    this._ws.onmessage = async (evt) => {
      try {
        const event = JSON.parse(evt.data);
        await this._handleEvent(event);
      } catch { /* ignore malformed frames */ }
    };

    this._ws.onclose = (closeEvt) => {
      console.log(`[BgEventClient] Disconnected code=${closeEvt.code} cursor=${this._lastEventId}`);
      this._syncState = 'offline';
      this._clearPingAndGap();
      this._broadcastToUI({ type: 'sync_state', state: 'offline' });
      if (!this._stopped && closeEvt.code !== 4001) {
        this._scheduleReconnect();
      }
    };

    this._ws.onerror = () => { /* onclose fires next */ };
  }

  async _handleEvent(event) {
    const type = event?.type;

    // ── Control frames ──────────────────────────────────────────────────────
    if (type === 'heartbeat' || type === 'pong') {
      this._lastHeartbeatMs = Date.now();
      this._resetGapDetection();
      return;
    }

    if (type === 'connected') {
      // Server acknowledged our cursor — mark live
      this._syncState = 'live';
      this._broadcastToUI({ type: 'sync_state', state: 'live' });
      return;
    }

    if (type === 'resync_complete') {
      // All catchup events sent; now flush offline queue
      await this._flushOfflineQueue();
      return;
    }

    // ── Idempotency guard ───────────────────────────────────────────────────
    const incomingId = event.event_id || event._stream_id;
    if (incomingId && this._lastEventId && this._lastEventId !== '0-0') {
      if (_compareStreamIds(incomingId, this._lastEventId) <= 0) {
        return; // already applied
      }
    }

    // ── Sequence Gap Detection ──────────────────────────────────────────────
    if (typeof event.seq === 'number') {
      if (this._expectedSeq > 0 && event.seq > this._expectedSeq) {
        console.warn(`[BgEventClient] Gap detected (expected seq ${this._expectedSeq}, got ${event.seq}) — forcing resync`);
        this._clearAllTimers();
        this._closeWs();
        this._reconnectAttempt = 0;
        void this._connect();
        return;
      }
      this._expectedSeq = event.seq + 1;
    }

    // ── Advance cursor ──────────────────────────────────────────────────────
    if (incomingId) {
      this._lastEventId = incomingId;
      await this._saveCursor(incomingId);
    }

    // ── Persist recent events for cold-start hydration ─────────────────────
    if (type === 'roi.updated') {
      await this._saveRecentEvent(event);
    }

    // ── Broadcast to UI (popup + content scripts) ───────────────────────────
    this._broadcastToUI({ type: 'platform_event', event });

    // ── P0-2: Global Logout — session revoked by backend ────────────────────
    if (type === 'user.session.revoked') {
      console.warn('[BgEventClient] Session revoked by server — clearing all credentials');
      try {
        // Wipe all stored tokens, session data, and cached events
        await chrome.storage.local.remove([CURSOR_KEY, RECENT_EVENTS_KEY, 'auth_token', 'session']);
      } catch { /* best-effort */ }
      // Disconnect WebSocket immediately
      this.stop();
      // Notify popup to show re-auth prompt
      this._broadcastToUI({ type: 'session_revoked', reason: event?.payload?.reason || 'logout' });
    }
  }

  async _flushOfflineQueue() {
    if (this._offlineQueue.length === 0) { return; }
    const now = Date.now();
    
    // Discard events older than TTL (1 hour for telemetry, 5 min for others)
    const validActions = this._offlineQueue.filter(a => {
      const ttl = a.type === 'telemetry' ? 3600_000 : 300_000;
      return (now - a._queued_at) < ttl;
    });

    console.log(`[BgEventClient] Flushing ${validActions.length} queued actions (${this._offlineQueue.length - validActions.length} expired)`);
    this._offlineQueue = [];
    if (validActions.length === 0) return;

    // Broadcast queued actions so UI components can re-submit them
    this._broadcastToUI({ type: 'flush_queue', actions: validActions });
  }

  _broadcastToUI(msg) {
    try {
      chrome.runtime.sendMessage(msg).catch(() => { /* popup may be closed */ });
    } catch { /* ignore */ }
  }

  _sendRaw(msg) {
    if (this._ws?.readyState === WebSocket.OPEN) {
      this._ws.send(JSON.stringify(msg));
    }
  }

  _startPing() {
    this._clearPing();
    this._pingTimer = setInterval(() => {
      this._sendRaw({ type: 'ping' });
    }, PING_INTERVAL_MS);
  }

  _clearPing() {
    if (this._pingTimer !== null) {
      clearInterval(this._pingTimer);
      this._pingTimer = null;
    }
  }

  _startGapDetection() {
    this._clearGapDetection();
    this._gapTimer = setInterval(() => {
      const sinceHeartbeat = Date.now() - this._lastHeartbeatMs;
      if (this._lastHeartbeatMs > 0 && sinceHeartbeat > GAP_THRESHOLD_MS) {
        console.warn(`[BgEventClient] Gap detected (${sinceHeartbeat}ms) — forcing resync`);
        this._clearAllTimers();
        this._closeWs();
        this._reconnectAttempt = 0;
        void this._connect();
      }
    }, PING_INTERVAL_MS);
  }

  _clearGapDetection() {
    if (this._gapTimer !== null) {
      clearInterval(this._gapTimer);
      this._gapTimer = null;
    }
  }

  _resetGapDetection() {
    this._clearGapDetection();
    this._startGapDetection();
  }

  _clearPingAndGap() {
    this._clearPing();
    this._clearGapDetection();
  }

  _scheduleReconnect() {
    if (this._stopped) { return; }
    const delay = Math.min(
      BASE_RECONNECT_MS * 2 ** this._reconnectAttempt + Math.random() * RECONNECT_JITTER_MS,
      MAX_RECONNECT_MS,
    );
    this._reconnectAttempt++;
    console.log(`[BgEventClient] Reconnecting in ${Math.round(delay)}ms (attempt=${this._reconnectAttempt}, cursor=${this._lastEventId})`);
    this._reconnectTimer = setTimeout(() => void this._connect(), delay);
  }

  _clearAllTimers() {
    this._clearPingAndGap();
    if (this._reconnectTimer !== null) {
      clearTimeout(this._reconnectTimer);
      this._reconnectTimer = null;
    }
  }

  _closeWs() {
    try { this._ws?.close(); } catch { /* ignore */ }
    this._ws = null;
  }
}

// ── Utilities ─────────────────────────────────────────────────────────────────

/** Compare Redis stream IDs (format: "ms-seq"). Returns neg/0/pos like strcmp. */
function _compareStreamIds(a, b) {
  const parse = (id) => {
    const parts = String(id).split('-');
    return [parseInt(parts[0] || '0', 10), parseInt(parts[1] || '0', 10)];
  };
  const [aMs, aSeq] = parse(a);
  const [bMs, bSeq] = parse(b);
  if (aMs !== bMs) { return aMs - bMs; }
  return aSeq - bSeq;
}

// ── Singleton ─────────────────────────────────────────────────────────────────
export const bgEventClient = new BackgroundEventClient();
