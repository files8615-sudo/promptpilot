/**
 * STEP 8 — Performance Instrumentation
 * Tracks worker vs main-thread task timing.
 * Logs to console in dev, sends to Sentry in prod.
 */
import * as Sentry from '@sentry/react';
import type { PerfMark } from '../../workers/types';

const DEV = import.meta.env.DEV;

// ── Session-level perf store ─────────────────────────────────────────────────

const perfLog: PerfMark[] = [];

export function recordPerfMark(mark: PerfMark): void {
  perfLog.push(mark);

  if (DEV) {
    const tag = mark.workerUsed ? '🔧 Worker' : '🖥️  MainThread';
    const flag = mark.durationMs > 50 ? '⚠️ SLOW' : '✅';
    console.log(
      `${flag} ${tag} [${mark.taskId}] ${mark.durationMs.toFixed(1)}ms — input: ${mark.inputSize}`
    );
  }

  // Report slow tasks to Sentry (non-blocking)
  if (mark.durationMs > 100) {
    try {
      Sentry.addBreadcrumb({
        category: 'perf.worker',
        message: `Slow task: ${mark.taskId}`,
        level: 'warning',
        data: mark,
      });
    } catch { /* Sentry not initialized */ }
  }
}

export function getPerfLog(): PerfMark[] {
  return [...perfLog];
}

export function clearPerfLog(): void {
  perfLog.length = 0;
}

// ── Long Task Observer (FPS proxy) ───────────────────────────────────────────

let longTaskObserver: PerformanceObserver | null = null;

export function startLongTaskMonitor(): void {
  if (!('PerformanceObserver' in window)) return;

  try {
    longTaskObserver = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (entry.duration > 50) { // >50ms = jank
          if (DEV) {
            console.warn(`⚠️ Long task detected: ${entry.duration.toFixed(0)}ms`);
          }
          try {
            Sentry.addBreadcrumb({
              category: 'perf.longtask',
              message: `Long task: ${entry.duration.toFixed(0)}ms`,
              level: 'warning',
            });
          } catch { /* ignore */ }
        }
      }
    });
    longTaskObserver.observe({ type: 'longtask', buffered: true });
  } catch { /* browser may not support longtask */ }
}

export function stopLongTaskMonitor(): void {
  longTaskObserver?.disconnect();
  longTaskObserver = null;
}

// ── Simple frame rate tracker ────────────────────────────────────────────────

let fpsRafId: number | null = null;
let fpsCallback: ((fps: number) => void) | null = null;

export function startFpsMonitor(cb: (fps: number) => void): void {
  fpsCallback = cb;
  let last = performance.now();
  let frames = 0;

  const tick = () => {
    frames++;
    const now = performance.now();
    if (now - last >= 1000) {
      fpsCallback?.(frames);
      frames = 0;
      last = now;
    }
    fpsRafId = requestAnimationFrame(tick);
  };

  fpsRafId = requestAnimationFrame(tick);
}

export function stopFpsMonitor(): void {
  if (fpsRafId != null) cancelAnimationFrame(fpsRafId);
  fpsRafId = null;
  fpsCallback = null;
}
