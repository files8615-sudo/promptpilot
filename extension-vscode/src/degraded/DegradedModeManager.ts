/**
 * src/degraded/DegradedModeManager.ts
 * =====================================
 * 4-state connectivity state machine for crash-safe degraded mode.
 *
 * States:
 *   ONLINE     — all services healthy, full functionality
 *   DEGRADED   — backend reachable but WebSocket/partial services failing
 *   OFFLINE    — backend completely unreachable; cache-only mode
 *   RECOVERING — backend just came back; awaiting WS reconnect before ONLINE
 *
 * Transitions:
 *   HTTP success            → record success; OFFLINE/RECOVERING → RECOVERING/ONLINE
 *   HTTP failure × 3       → ONLINE/DEGRADED → DEGRADED/OFFLINE
 *   WS connected           → RECOVERING → ONLINE
 *   WS disconnected        → ONLINE → DEGRADED
 *   All services healthy   → any → ONLINE
 */

import * as vscode from 'vscode';

export type ConnectivityMode = 'ONLINE' | 'DEGRADED' | 'OFFLINE' | 'RECOVERING';

interface ModeChangeEvent {
  previous: ConnectivityMode;
  current:  ConnectivityMode;
  reason:   string;
}

type ModeChangeCallback = (event: ModeChangeEvent) => void;

export class DegradedModeManager implements vscode.Disposable {
  private _mode: ConnectivityMode = 'ONLINE';
  private _consecutiveFailures  = 0;
  private _consecutiveSuccesses = 0;
  private _wsConnected          = false;
  private _callbacks: Set<ModeChangeCallback> = new Set();

  // Thresholds
  private static readonly FAILURES_TO_DEGRADED = 2;
  private static readonly FAILURES_TO_OFFLINE   = 5;
  private static readonly SUCCESSES_TO_RECOVER  = 2;

  // ── Public API ─────────────────────────────────────────────────────────────

  getMode(): ConnectivityMode {
    return this._mode;
  }

  isOnline(): boolean {
    return this._mode === 'ONLINE' || this._mode === 'RECOVERING';
  }

  isCacheOnly(): boolean {
    return this._mode === 'OFFLINE';
  }

  /** Call when any HTTP request to the backend succeeds. */
  recordSuccess(): void {
    this._consecutiveFailures = 0;
    this._consecutiveSuccesses++;

    if (this._mode === 'OFFLINE' || this._mode === 'DEGRADED') {
      this._transition('RECOVERING', 'HTTP requests succeeding again');
    } else if (this._mode === 'RECOVERING' &&
               this._consecutiveSuccesses >= DegradedModeManager.SUCCESSES_TO_RECOVER &&
               this._wsConnected) {
      this._transition('ONLINE', 'All services healthy');
    }
  }

  /** Call when any HTTP request to the backend fails. */
  recordFailure(reason: string): void {
    this._consecutiveSuccesses = 0;
    this._consecutiveFailures++;

    if (this._consecutiveFailures >= DegradedModeManager.FAILURES_TO_OFFLINE) {
      this._transition('OFFLINE', `${reason} (${this._consecutiveFailures} consecutive failures)`);
    } else if (this._consecutiveFailures >= DegradedModeManager.FAILURES_TO_DEGRADED &&
               this._mode === 'ONLINE') {
      this._transition('DEGRADED', `${reason} (${this._consecutiveFailures} consecutive failures)`);
    }
  }

  /** Call when the WebSocket successfully connects. */
  recordWsConnected(): void {
    this._wsConnected = true;
    if (this._mode === 'RECOVERING' &&
        this._consecutiveSuccesses >= DegradedModeManager.SUCCESSES_TO_RECOVER) {
      this._transition('ONLINE', 'WebSocket reconnected — all services healthy');
    } else if (this._mode === 'DEGRADED') {
      this._transition('RECOVERING', 'WebSocket reconnected');
    }
  }

  /** Call when the WebSocket disconnects unexpectedly. */
  recordWsDisconnected(reason?: string): void {
    this._wsConnected = false;
    if (this._mode === 'ONLINE') {
      this._transition('DEGRADED', reason ?? 'WebSocket disconnected');
    }
  }

  /** Subscribe to mode changes. Returns a disposable. */
  onModeChange(callback: ModeChangeCallback): vscode.Disposable {
    this._callbacks.add(callback);
    return {
      dispose: () => this._callbacks.delete(callback),
    };
  }

  dispose(): void {
    this._callbacks.clear();
  }

  // ── Private ────────────────────────────────────────────────────────────────

  private _transition(next: ConnectivityMode, reason: string): void {
    if (this._mode === next) { return; }
    const event: ModeChangeEvent = { previous: this._mode, current: next, reason };
    this._mode = next;
    for (const cb of this._callbacks) {
      try { cb(event); } catch { /* never crash the state machine */ }
    }
  }
}

// Module-level singleton
export const degradedMode = new DegradedModeManager();
