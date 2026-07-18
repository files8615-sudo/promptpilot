/**
 * Real-Time Event Client — VS Code Extension (v2 — Guaranteed Delivery)
 * =======================================================================
 * Implements the authoritative "no missed events" protocol:
 *
 * CURSOR CONTRACT:
 *   - Persists last_event_id in VS Code globalState (survives restart)
 *   - Sends last_event_id on every WS connect → server replays missed events
 *   - Applies idempotency: skips events where event_id <= last_event_id
 *   - Detects gaps from heartbeat sequence and forces resync
 *
 * RECONNECT PROTOCOL:
 *   1. WS closes → schedule reconnect with exponential backoff
 *   2. On open: send last_event_id in URL → server replays missed events
 *   3. Apply catchup events (event._catchup = true) in order
 *   4. Resume live PubSub feed
 *
 * USAGE:
 *   import { eventClient } from './eventClient';
 *   eventClient.setContext(extensionContext);          // call first
 *   eventClient.on('roi.updated', (event) => { ... });
 *   eventClient.connect(apiBaseUrl, tokenProvider);
 */

import * as vscode from 'vscode';
import {
  createAbortScope,
  getBackoffDelay,
  isAuthCloseCode,
  logStructured,
  raceWithAbort,
  stringifyError,
} from './reliability';

export interface PlatformEvent {
  /** Authoritative cursor: Redis stream entry ID (e.g. "1746000000000-0") */
  event_id?: string;
  type: string;
  tenant_id?: string;
  user_id?: string;
  analysis_id?: string;
  /** Epoch milliseconds — for latency measurement */
  ts?: number;
  /** Legacy epoch seconds */
  timestamp?: number;
  payload?: Record<string, unknown>;
  /** True if this event was replayed from stream on reconnect */
  _catchup?: boolean;
  /** Backward compat alias for event_id */
  _stream_id?: string;
}

type EventHandler = (event: PlatformEvent) => void;

// ── Constants ─────────────────────────────────────────────────────────────────
const PING_INTERVAL_MS        = 25_000;
const MAX_RECONNECT_DELAY_MS  = 30_000;
const BASE_RECONNECT_DELAY_MS = 1_000;
const RECONNECT_JITTER_MS     = 500;
const CONNECT_TIMEOUT_MS      = 10_000;
/** Gap threshold: if heartbeat is missing for 2x ping interval, force resync */
const GAP_THRESHOLD_MS        = PING_INTERVAL_MS * 2 + 5_000;

/** Hard cap on reconnect attempts before entering permanent offline mode */
const MAX_RECONNECT_ATTEMPTS  = 20;
/** Storm window: if ≥ STORM_THRESHOLD disconnects in this window, double backoff cap */
const STORM_WINDOW_MS         = 60_000;
const STORM_THRESHOLD         = 5;
/** Additional jitter multiplier: ±20% of computed delay */
const JITTER_FACTOR           = 0.2;

const CURSOR_STORAGE_KEY         = 'platform.event.lastEventId';
/** Cursor timestamp key — paired with CURSOR_STORAGE_KEY to detect stale cursors */
const CURSOR_TIMESTAMP_KEY       = 'platform.event.lastEventIdTs';
/** RT-M1: Discard cursors older than 24 hours to avoid overwhelming the server
 *  with a massive replay backlog or requesting purged events. */
const CURSOR_STALENESS_MS        = 24 * 60 * 60 * 1000;

class EventClient {
  private ws: WebSocket | null                                = null;
  private handlers = new Map<string, Set<EventHandler>>();
  private pingTimer: ReturnType<typeof setInterval> | null  = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private gapTimer: ReturnType<typeof setTimeout> | null    = null;
  private _forceRefreshOnNextConnect = false;
  private reconnectAttempt                                  = 0;
  private connectPromise: Promise<void> | null              = null;
  private connectAbortController: AbortController | null    = null;
  private connectionEpoch                                  = 0;
  private _lastEventId                                      = '0-0';
  private _apiBaseUrl                                       = '';
  private _tokenProvider: ((signal?: AbortSignal, forceRefresh?: boolean) => Promise<string | undefined>) | null = null;
  private _stopped                                          = false;
  private _context: vscode.ExtensionContext | null          = null;
  private _lastHeartbeatMs                                  = 0;
  private _disconnectHistory: number[] = [];   // timestamps for storm detection
  private _stormActive = false;                // doubled backoff when storm detected
  private _permanentlyOffline = false;         // set after MAX_RECONNECT_ATTEMPTS

  // ── Public API ──────────────────────────────────────────────────────────────

  /**
   * MUST be called before connect().
   * Provides access to VS Code globalState for cursor persistence.
   */
  setContext(ctx: vscode.ExtensionContext): void {
    this._context = ctx;
    // Restore persisted cursor from previous session, but discard if stale.
    // RT-M1: A cursor older than CURSOR_STALENESS_MS (24h) is discarded so
    // we don't request a massive event replay or reference purged stream IDs.
    const stored    = ctx.globalState.get<string>(CURSOR_STORAGE_KEY);
    const storedTs  = ctx.globalState.get<number>(CURSOR_TIMESTAMP_KEY) ?? 0;
    const ageMs     = Date.now() - storedTs;
    if (stored && stored !== '0-0' && ageMs < CURSOR_STALENESS_MS) {
      this._lastEventId = stored;
    } else if (stored && stored !== '0-0' && ageMs >= CURSOR_STALENESS_MS) {
      logStructured('warn', 'eventClient', 'cursor discarded: too stale for replay', {
        cursor: stored,
        ageHours: Math.round(ageMs / 3_600_000),
        maxAgeHours: CURSOR_STALENESS_MS / 3_600_000,
      });
      // Reset to full-sync starting point
      void ctx.globalState.update(CURSOR_STORAGE_KEY, '0-0');
      void ctx.globalState.update(CURSOR_TIMESTAMP_KEY, Date.now());
    }
  }

  /** Register a handler for a specific event type. Returns unsubscribe fn. */
  on(eventType: string, handler: EventHandler): () => void {
    if (!this.handlers.has(eventType)) {
      this.handlers.set(eventType, new Set());
    }
    this.handlers.get(eventType)!.add(handler);
    return () => this.handlers.get(eventType)?.delete(handler);
  }

  /** Register a handler for ALL events (wildcard). */
  onAny(handler: EventHandler): () => void {
    return this.on('*', handler);
  }

  /** Start the client. Call once after extension activation. */
  async connect(
    apiBaseUrl: string,
    tokenProvider: (signal?: AbortSignal, forceRefresh?: boolean) => Promise<string | undefined>,
  ): Promise<void> {
    this._stopped        = false;
    this._apiBaseUrl     = apiBaseUrl;
    this._tokenProvider  = tokenProvider;
    this.connectAbortController?.abort();
    this._clearAllTimers();
    this._closeWs();
    await this._requestConnect(true);
  }

  /** Cleanly shut down (e.g., on extension deactivate). */
  disconnect(): void {
    this._stopped = true;
    this.connectAbortController?.abort();
    this.connectAbortController = null;
    this._clearAllTimers();
    this._closeWs();
  }

  /** Force reconnect (e.g., after settings change or token refresh). */
  async reconnect(): Promise<void> {
    this._stopped = false;
    this.connectAbortController?.abort();
    this._clearAllTimers();
    this._closeWs();
    this.reconnectAttempt = 0;
    await this._requestConnect(true);
  }

  clearHandlers(): void {
    this.handlers.clear();
  }

  /** Current cursor value (for debugging/observability). */
  get lastEventId(): string {
    return this._lastEventId;
  }

  // ── Private ────────────────────────────────────────────────────────────────

  private async _requestConnect(resetBackoff: boolean): Promise<void> {
    if (this.connectPromise) {
      return this.connectPromise;
    }

    this.connectPromise = this._doConnect(resetBackoff).finally(() => {
      this.connectPromise = null;
    });

    return this.connectPromise;
  }

  private async _doConnect(resetBackoff: boolean): Promise<void> {
    if (this._stopped || !this._apiBaseUrl || !this._tokenProvider) { return; }

    // Validate backend URL for secure transport
    const validationError = this._validateBackendUrl(this._apiBaseUrl);
    if (validationError) {
      logStructured('error', 'eventClient', 'backend url rejected', { validationError, apiBaseUrl: this._apiBaseUrl });
      // Don't reconnect; user must fix config
      return;
    }

    if (resetBackoff) {
      this.reconnectAttempt = 0;
    }

    this.connectAbortController?.abort();
    this.connectAbortController = new AbortController();
    const epoch = ++this.connectionEpoch;
    const connectScope = createAbortScope({
      parent: this.connectAbortController.signal,
      timeoutMs: CONNECT_TIMEOUT_MS,
      timeoutMessage: 'Websocket connect timed out',
    });

    let token: string | undefined;
    try {
      token = await raceWithAbort(
        Promise.resolve().then(() => this._tokenProvider?.(connectScope.signal, this._forceRefreshOnNextConnect)),
        connectScope.signal,
      );
      this._forceRefreshOnNextConnect = false;
    } catch (error) {
      connectScope.cleanup();
      if (!this._stopped && epoch === this.connectionEpoch && !connectScope.signal.aborted) {
        logStructured('warn', 'eventClient', 'token acquisition failed', { error: stringifyError(error) });
      }
      return;
    } finally {
      connectScope.cleanup();
    }

    if (this._stopped || epoch !== this.connectionEpoch) {
      return;
    }

    if (!token) {
      logStructured('info', 'eventClient', 'no token available; websocket connect skipped', { apiBaseUrl: this._apiBaseUrl });
      return;
    }

    const wsBase = this._apiBaseUrl
      .replace(/^https:\/\//, 'wss://')
      .replace(/^http:\/\//, 'ws://')
      .replace(/\/$/, '');

    // P1-2 SECURITY FIX: Pass token via query parameter instead of subprotocol
    // to prevent JWT leakage in WebSocket upgrade request headers logged by proxies.
    // The token is still transmitted over TLS (wss://) so it remains encrypted in transit.
    const url = `${wsBase}/ws/events?last_event_id=${encodeURIComponent(this._lastEventId)}&token=${encodeURIComponent(token)}`;

    try {
      // No longer pass token in subprotocol array - server reads from query param
      const socket = new WebSocket(url);
      this.ws = socket;
      this._attachHandlers(socket, epoch);
      logStructured('info', 'eventClient', 'websocket connect started', { apiBaseUrl: this._apiBaseUrl, cursor: this._lastEventId, epoch });
    } catch (err) {
      logStructured('error', 'eventClient', 'websocket creation failed', { error: stringifyError(err), epoch });
      this._scheduleReconnect(epoch, false);
    }
  }

  private _validateBackendUrl(url: string): string | null {
    try {
      const parsed = new URL(url);
      const host = parsed.hostname || '';
      const isLocalhost = host === 'localhost' || host === '127.0.0.1' || host === '::1';

      // Allow cleartext only for localhost
      if (!isLocalhost && parsed.protocol !== 'https:') {
        return `Insecure backend URL detected. Remote backends must use https://. Got: ${url}`;
      }

      return null; // valid
    } catch {
      return `Invalid backend URL: ${url}`;
    }
  }

  private _attachHandlers(socket: WebSocket, epoch: number): void {
    if (!socket) { return; }

    socket.onopen = () => {
      if (epoch !== this.connectionEpoch || this._stopped || this.ws !== socket) {
        try { socket.close(); } catch { /* ignore */ }
        return;
      }

      logStructured('info', 'eventClient', 'websocket connected', { cursor: this._lastEventId, epoch });
      this.reconnectAttempt = 0;
      this._lastHeartbeatMs = Date.now();
      this._startPing();
      this._startGapDetection();
      // Emit synthetic event for DegradedModeManager
      this._handleEvent({ type: 'ws_connected', ts: Date.now() });
    };

    socket.onmessage = (msgEvent) => {
      if (epoch !== this.connectionEpoch || this._stopped || this.ws !== socket) {
        return;
      }

      try {
        const event = JSON.parse(msgEvent.data as string) as PlatformEvent;
        this._handleEvent(event);
      } catch {
        logStructured('warn', 'eventClient', 'malformed websocket frame ignored', { epoch });
      }
    };

    socket.onclose = (closeEvent) => {
      if (epoch !== this.connectionEpoch || this.ws !== socket) {
        return;
      }

      logStructured('warn', 'eventClient', 'websocket disconnected', {
        code: closeEvent.code,
        reason: closeEvent.reason,
        cursor: this._lastEventId,
        epoch,
      });
      this._clearAllTimers();
      // Emit synthetic event for DegradedModeManager
      this._handleEvent({ type: 'ws_disconnected', payload: { reason: closeEvent.reason, code: closeEvent.code }, ts: Date.now() });

      if (isAuthCloseCode(closeEvent.code)) {
        logStructured('warn', 'eventClient', 'auth failure close code received; triggering reconnect with fresh token', {
          code: closeEvent.code,
          reason: closeEvent.reason,
          cursor: this._lastEventId,
        });
        this._forceRefreshOnNextConnect = true;
        // Do not stop. Allow _scheduleReconnect to run.
      } else if (!this._stopped) {
        this._scheduleReconnect(epoch, false);
      }
      
      if (this._forceRefreshOnNextConnect) {
        this._scheduleReconnect(epoch, false);
      }
    };

    socket.onerror = () => {
      logStructured('warn', 'eventClient', 'websocket error observed', { epoch, cursor: this._lastEventId });
    };
  }

  private _handleEvent(event: PlatformEvent): void {
    // Track heartbeat for gap detection
    if (event.type === 'heartbeat' || event.type === 'pong') {
      this._lastHeartbeatMs = Date.now();
      this._resetGapDetection();
      return; // control frames, don't route to handlers
    }

    // Idempotency: skip events we've already applied
    const incomingId = event.event_id || event._stream_id;
    if (incomingId && this._lastEventId && this._lastEventId !== '0-0') {
      if (this._compareStreamIds(incomingId, this._lastEventId) <= 0) {
        // Already applied (duplicate from catchup overlap)
        return;
      }
    }

    // Advance cursor
    if (incomingId) {
      this._lastEventId = incomingId;
      this._persistCursor(incomingId);
    }

    const handlers = [
      ...(this.handlers.get(event.type) ?? []),
      ...(this.handlers.get('*') ?? []),
    ];

    for (const handler of handlers) {
      queueMicrotask(() => {
        try {
          void Promise.resolve(handler(event)).catch((error) => {
            logStructured('error', 'eventClient', 'event handler rejected', {
              eventType: event.type,
              error: stringifyError(error),
            });
          });
        } catch (error) {
          logStructured('error', 'eventClient', 'event handler threw', {
            eventType: event.type,
            error: stringifyError(error),
          });
        }
      });
    }
  }

  private _compareStreamIds(a: string, b: string): number {
    // Redis stream IDs: "ms-seq". Compare numerically.
    const parse = (id: string): [number, number] => {
      const parts = id.split('-');
      return [parseInt(parts[0] || '0', 10), parseInt(parts[1] || '0', 10)];
    };
    const [aMs, aSeq] = parse(a);
    const [bMs, bSeq] = parse(b);
    if (aMs !== bMs) { return aMs - bMs; }
    return aSeq - bSeq;
  }

  private _persistCursor(id: string): void {
    try {
      // RT-M1: Persist cursor alongside a timestamp so setContext() can
      // detect and discard stale cursors older than CURSOR_STALENESS_MS.
      this._context?.globalState.update(CURSOR_STORAGE_KEY, id);
      this._context?.globalState.update(CURSOR_TIMESTAMP_KEY, Date.now());
    } catch {
      // best-effort persistence
    }
  }

  private _sendRaw(msg: Record<string, unknown>): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(msg));
    }
  }

  private _startPing(): void {
    this._clearPing();
    this.pingTimer = setInterval(() => {
      this._sendRaw({ type: 'ping' });
    }, PING_INTERVAL_MS);
  }

  private _clearPing(): void {
    if (this.pingTimer !== null) {
      clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }

  private _startGapDetection(): void {
    this._clearGapDetection();
    this.gapTimer = setInterval(() => {
      const sinceHeartbeat = Date.now() - this._lastHeartbeatMs;
      if (this._lastHeartbeatMs > 0 && sinceHeartbeat > GAP_THRESHOLD_MS) {
        logStructured('warn', 'eventClient', 'heartbeat gap detected', { sinceHeartbeat, cursor: this._lastEventId });
        this._clearAllTimers();
        this._closeWs();
        this._scheduleReconnect(this.connectionEpoch, true);
      }
    }, PING_INTERVAL_MS);
  }

  private _clearGapDetection(): void {
    if (this.gapTimer !== null) {
      clearInterval(this.gapTimer);
      this.gapTimer = null;
    }
  }

  private _resetGapDetection(): void {
    this._clearGapDetection();
    this._startGapDetection();
  }

  private _scheduleReconnect(epoch: number, immediate: boolean): void {
    if (this._stopped || epoch !== this.connectionEpoch) { return; }
    if (this.reconnectTimer !== null) { return; }

    // Storm detection: record this disconnect timestamp
    const now = Date.now();
    this._disconnectHistory.push(now);
    // Purge old entries outside the storm window
    this._disconnectHistory = this._disconnectHistory.filter(t => now - t < STORM_WINDOW_MS);

    // Check for reconnect storm
    if (this._disconnectHistory.length >= STORM_THRESHOLD && !this._stormActive) {
      this._stormActive = true;
      logStructured('warn', 'eventClient', 'reconnect storm detected — doubling backoff cap', {
        disconnects: this._disconnectHistory.length,
        window_ms: STORM_WINDOW_MS,
      });
    }

    // Check hard cap
    if (this.reconnectAttempt >= MAX_RECONNECT_ATTEMPTS) {
      this._permanentlyOffline = true;
      logStructured('error', 'eventClient', 'max reconnect attempts reached — entering permanent offline mode', {
        attempts: this.reconnectAttempt,
      });
      return; // Stop reconnecting
    }

    let delay: number;
    if (immediate) {
      delay = 0;
    } else {
      const baseCap = this._stormActive ? MAX_RECONNECT_DELAY_MS * 2 : MAX_RECONNECT_DELAY_MS;
      const baseDelay = getBackoffDelay(this.reconnectAttempt, {
        baseMs: BASE_RECONNECT_DELAY_MS,
        maxMs: baseCap,
        jitterMs: RECONNECT_JITTER_MS,
      });
      // Apply ±JITTER_FACTOR randomness on top of existing jitter
      const extraJitter = (Math.random() * 2 - 1) * JITTER_FACTOR * baseDelay;
      delay = Math.round(baseDelay + extraJitter);
    }

    this.reconnectAttempt++;
    logStructured('info', 'eventClient', 'reconnect scheduled', {
      attempt: this.reconnectAttempt,
      delayMs: Math.round(delay),
      cursor: this._lastEventId,
      epoch,
      stormActive: this._stormActive,
    });
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      void this._requestConnect(false).catch((error) => {
        logStructured('error', 'eventClient', 'reconnect attempt failed', { error: stringifyError(error), epoch });
      });
    }, delay);
  }

  /** True after MAX_RECONNECT_ATTEMPTS failures — caller should show offline UI */
  get isPermanentlyOffline(): boolean {
    return this._permanentlyOffline;
  }

  /** Reset permanent offline state (call when user manually triggers reconnect) */
  resetOffline(): void {
    this._permanentlyOffline = false;
    this._stormActive = false;
    this._disconnectHistory = [];
    this.reconnectAttempt = 0;
  }

  private _clearAllTimers(): void {
    this._clearPing();
    this._clearGapDetection();
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private _closeWs(): void {
    const socket = this.ws;
    this.ws = null;
    if (socket) {
      socket.onopen = null;
      socket.onmessage = null;
      socket.onerror = null;
      socket.onclose = null;
      try { socket.close(); } catch { /* ignore */ }
    }
  }
}

/** Singleton event client for the VS Code extension. */
export const eventClient = new EventClient();
