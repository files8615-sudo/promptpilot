/**
 * src/backpressure.js — SSE Backpressure & Render Queue
 * =======================================================
 * Prevents SSE event bursts from causing render storms, Zustand thrashing,
 * or browser frame freezes.
 *
 * DESIGN:
 *   - Ring buffer: up to MAX_QUEUE_DEPTH events held
 *   - 60ms batch flush via setInterval
 *   - requestAnimationFrame scheduling for Zustand updates
 *   - Graceful drop: when buffer > WARN_THRESHOLD, emit warning and drop oldest
 *   - Throttled dispatch: Zustand updates are coalesced per flush cycle
 *
 * USAGE (in useBackgroundEvents.js or store.js):
 *   import { eventQueue } from './backpressure.js';
 *   eventQueue.push(event);
 *   eventQueue.onFlush(batch => applyBatchToStore(batch));
 */

// ── Constants ─────────────────────────────────────────────────────────────────
const MAX_QUEUE_DEPTH  = 500;
const WARN_THRESHOLD   = 450;
const FLUSH_INTERVAL_MS = 60;   // Batch window
const RAF_THROTTLE_MS  = 16;    // ~60fps

// ── Backpressure Event Queue ──────────────────────────────────────────────────

class BackpressureQueue {
  /** @type {Array<object>} */        _buffer       = [];
  /** @type {Array<Function>} */      _flushHandlers = [];
  /** @type {number|null} */          _flushTimer   = null;
  /** @type {number} */               _droppedCount = 0;
  /** @type {number|null} */          _rafHandle    = null;
  /** @type {number} */               _lastRaf      = 0;

  constructor() {
    this._startFlushLoop();
  }

  // ── Public ──────────────────────────────────────────────────────────────────

  /**
   * Push an event into the buffer.
   * If the buffer is above WARN_THRESHOLD, the oldest event is dropped.
   * @param {object} event
   */
  push(event) {
    if (this._buffer.length >= MAX_QUEUE_DEPTH) {
      // Graceful drop: remove oldest
      this._buffer.shift();
      this._droppedCount++;
      if (this._droppedCount % 10 === 1) {
        console.warn(`[Backpressure] Queue full — dropped ${this._droppedCount} events. Consider reducing SSE emit rate.`);
      }
    } else if (this._buffer.length >= WARN_THRESHOLD) {
      console.warn(`[Backpressure] Queue depth ${this._buffer.length}/${MAX_QUEUE_DEPTH} — approaching limit.`);
    }
    this._buffer.push(event);
  }

  /**
   * Register a handler called with each flushed batch.
   * Handler receives an array of events to apply atomically.
   * @param {(batch: object[]) => void} handler
   * @returns {() => void} unsubscribe
   */
  onFlush(handler) {
    this._flushHandlers.push(handler);
    return () => {
      this._flushHandlers = this._flushHandlers.filter(h => h !== handler);
    };
  }

  /**
   * Drain all pending events immediately (for cleanup / tests).
   */
  flush() {
    this._doFlush();
  }

  /**
   * Stop the flush loop (e.g., on extension unload).
   */
  stop() {
    if (this._flushTimer !== null) {
      clearInterval(this._flushTimer);
      this._flushTimer = null;
    }
    if (this._rafHandle !== null) {
      cancelAnimationFrame(this._rafHandle);
      this._rafHandle = null;
    }
  }

  /** @returns {{ buffered: number, dropped: number }} */
  stats() {
    return { buffered: this._buffer.length, dropped: this._droppedCount };
  }

  // ── Private ─────────────────────────────────────────────────────────────────

  _startFlushLoop() {
    this._flushTimer = setInterval(() => this._scheduleFlush(), FLUSH_INTERVAL_MS);
  }

  _scheduleFlush() {
    if (this._buffer.length === 0) return;

    // Use rAF when available for frame-aligned updates; fall back to microtask
    if (typeof requestAnimationFrame === 'function') {
      const now = Date.now();
      if (this._rafHandle !== null || now - this._lastRaf < RAF_THROTTLE_MS) return;
      this._rafHandle = requestAnimationFrame(() => {
        this._lastRaf = Date.now();
        this._rafHandle = null;
        this._doFlush();
      });
    } else {
      // Service-worker context — no rAF, flush directly
      this._doFlush();
    }
  }

  _doFlush() {
    if (this._buffer.length === 0) return;
    const batch = this._buffer.splice(0);  // Drain atomically
    for (const handler of this._flushHandlers) {
      try {
        handler(batch);
      } catch (err) {
        console.error('[Backpressure] Flush handler error:', err);
      }
    }
  }
}

// ── Singleton ─────────────────────────────────────────────────────────────────
export const eventQueue = new BackpressureQueue();
