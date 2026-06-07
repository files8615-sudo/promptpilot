/**
 * useBackgroundEvents — Browser Extension React Hook (Enterprise Edition)
 * ========================================================================
 * Subscribes to real-time events broadcast from the background service worker.
 *
 * ENTERPRISE UPGRADE:
 *   ALL incoming chrome.runtime.onMessage events are now pushed through the
 *   backpressure queue (eventQueue.push) instead of directly calling store actions.
 *   The queue batches events into 60ms windows and applies them atomically via
 *   store.applyEventBatch() — preventing SSE burst → render storm → freeze.
 *
 * FLOW:
 *   Background SW → chrome.runtime.sendMessage
 *   → useBackgroundEvents → eventQueue.push(event)   ← new
 *   → 60ms flush → requestAnimationFrame
 *   → store.applyEventBatch(batch) → single Zustand set()
 *   → ROICard / AnalysisResult re-render (at most 60fps)
 *
 * COLD START:
 *   Loads recent ROI events from chrome.storage.local to hydrate instantly
 *   before the WS connection is established.
 *
 * USAGE:
 *   // In App.jsx root (once):
 *   useBackgroundEvents();
 */

import { useEffect } from 'react';
import { useStore } from '../store';
import { eventQueue } from '../backpressure';

const RECENT_EVENTS_KEY = 'bg_recent_events';

/**
 * Subscribes to background service worker events and routes them through
 * the backpressure queue for batched, frame-aligned Zustand updates.
 * Must be called once in the App root.
 */
export function useBackgroundEvents() {
  const { applyLiveROI, setSyncState, applyEventBatch } = useStore();

  useEffect(() => {
    // ── Cold start: hydrate from storage before WS is live ────────────────────
    if (typeof chrome !== 'undefined' && chrome?.storage?.local) {
      chrome.storage.local.get([RECENT_EVENTS_KEY], (result) => {
        const recent = Array.isArray(result?.[RECENT_EVENTS_KEY]) ? result[RECENT_EVENTS_KEY] : [];
        if (recent.length > 0) {
          const latest = recent[0];
          if (latest?.payload?.roi_metrics) {
            // Cold-start hydration bypasses queue for immediate paint
            applyLiveROI(latest.payload.roi_metrics, latest.event_id);
            setSyncState('stale');
          }
        }
      });
    }

    // ── Wire queue flush → store batch apply ──────────────────────────────────
    // The eventQueue already has a global onFlush handler registered in
    // store.initializeStore(). This ensures the queue is consumed even before
    // initializeStore() is called (e.g., early messages during cold start).
    const unsubFlush = eventQueue.onFlush((batch) => {
      applyEventBatch(batch);
    });

    // ── Runtime messages from background → backpressure queue ─────────────────
    function handleMessage(msg) {
      if (!msg || typeof msg !== 'object') return;

      switch (msg.type) {
        case 'platform_event':
          // Route through backpressure — NEVER call applyLiveROI directly here
          eventQueue.push({ type: 'platform_event', payload: msg.event, event_id: msg.event?.event_id });
          break;

        case 'sync_state':
          // Sync state is low-frequency — route through queue for consistency
          eventQueue.push({ type: 'sync_state', state: msg.state ?? 'offline' });
          break;

        case 'session_revoked':
          // Session revocation is urgent — apply immediately, bypass queue
          applyEventBatch([{ type: 'session_revoked', payload: msg }]);
          break;

        case 'flush_queue':
          // Background asking UI to re-submit offline actions
          // Handled by store if needed
          break;

        default:
          break;
      }
    }

    chrome.runtime.onMessage.addListener(handleMessage);

    return () => {
      chrome.runtime.onMessage.removeListener(handleMessage);
      unsubFlush();
    };
  }, [applyLiveROI, setSyncState, applyEventBatch]);
}
