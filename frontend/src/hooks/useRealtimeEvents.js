/**
 * useRealtimeEvents — Web App React Hook
 * =========================================
 * Manages the persistent WebSocket connection to the backend event gateway.
 * Dispatches platform events to React state via Zustand invalidation signals.
 *
 * USAGE:
 *   // In App root or top-level provider:
 *   useRealtimeEvents({ apiBaseUrl, token });
 *
 *   // In any component:
 *   const needsRefresh = useRealtimeStore(s => s.historyNeedsRefresh);
 *   // React Query will re-fetch when the signal changes
 *
 * EVENTS HANDLED:
 *   roi.updated       → update ROI in current result (no full re-fetch)
 *   history.updated   → set historyNeedsRefresh signal (triggers React Query refetch)
 *   cache.hit         → update cache badge
 *   user.session.updated → invalidate session
 *   consistency.violation → log + soft refresh
 */

import { useEffect, useRef } from 'react';
import { create } from 'zustand';
import { useQueryClient } from '@tanstack/react-query';

// ── Real-time store (lightweight signal bus) ──────────────────────────────────
export const useRealtimeStore = create((set) => ({
  /** Increments whenever a roi.updated event arrives → triggers re-renders */
  roiVersion: 0,
  /** Last ROI payload from real-time event (overrides stale fetch data) */
  latestROI: null,
  /** Increments whenever history.updated arrives → signals React Query refetch */
  historyVersion: 0,
  /** Last cache.hit payload */
  lastCacheHit: null,
  /** WebSocket connection state */
  wsStatus: 'disconnected', // 'disconnected' | 'connecting' | 'connected' | 'error'

  _onROIUpdated: (payload) => set((s) => ({
    roiVersion: s.roiVersion + 1,
    latestROI: payload?.roi_metrics ?? null,
  })),
  _onHistoryUpdated: () => set((s) => ({ historyVersion: s.historyVersion + 1 })),
  _onCacheHit: (payload) => set({ lastCacheHit: payload }),
  _setWsStatus: (status) => set({ wsStatus: status }),
}));

// ── Hook ──────────────────────────────────────────────────────────────────────
const PING_MS = 30_000;
const BASE_DELAY_MS = 1_000;
const MAX_DELAY_MS = 30_000;

/**
 * @param {{ apiBaseUrl: string, token: string | null | undefined }} params
 */
export function useRealtimeEvents({ apiBaseUrl, token }) {
  const wsRef = useRef(null);
  const pingRef = useRef(null);
  const reconnectRef = useRef(null);
  const attemptsRef = useRef(0);
  const lastStreamIdRef = useRef('0-0');
  const queryClient = useQueryClient();

  const {
    _onROIUpdated,
    _onHistoryUpdated,
    _onCacheHit,
    _setWsStatus,
  } = useRealtimeStore.getState();

  useEffect(() => {
    if (!apiBaseUrl || !token) {
      _setWsStatus('disconnected');
      return;
    }

    let stopped = false;

    function connect() {
      if (stopped) return;

      const wsBase = apiBaseUrl
        .replace(/^https:\/\//, 'wss://')
        .replace(/^http:\/\//, 'ws://')
        .replace(/\/$/, '');
      const url = `${wsBase}/ws/events`;

      _setWsStatus('connecting');
      let ws;
      try {
        ws = new WebSocket(url, ['auth.bearer', `auth.token.${token}`]);
      } catch {
        _setWsStatus('error');
        scheduleReconnect();
        return;
      }
      wsRef.current = ws;

      ws.onopen = () => {
        _setWsStatus('connected');
        attemptsRef.current = 0;

        // Request catch-up events
        if (lastStreamIdRef.current !== '0-0') {
          ws.send(JSON.stringify({ type: 'subscribe_stream', last_id: lastStreamIdRef.current }));
        }

        // Keepalive ping
        pingRef.current = setInterval(() => {
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: 'ping' }));
          }
        }, PING_MS);
      };

      ws.onmessage = (evt) => {
        let event;
        try { event = JSON.parse(evt.data); } catch { return; }

        if (event._stream_id) {
          lastStreamIdRef.current = event._stream_id;
        }

        dispatchEvent(event, queryClient, { _onROIUpdated, _onHistoryUpdated, _onCacheHit });
      };

      ws.onclose = (closeEvt) => {
        _setWsStatus('disconnected');
        clearInterval(pingRef.current);
        // 4001 = bad auth, 4002 = service unavailable — don't reconnect
        if (!stopped && closeEvt.code !== 4001 && closeEvt.code !== 4002) {
          scheduleReconnect();
        }
      };

      ws.onerror = () => {
        _setWsStatus('error');
        // onclose fires next
      };
    }

    function scheduleReconnect() {
      if (stopped) return;
      const delay = Math.min(
        BASE_DELAY_MS * 2 ** attemptsRef.current + Math.random() * 500,
        MAX_DELAY_MS,
      );
      attemptsRef.current++;
      reconnectRef.current = setTimeout(connect, delay);
    }

    connect();

    return () => {
      stopped = true;
      clearInterval(pingRef.current);
      clearTimeout(reconnectRef.current);
      wsRef.current?.close();
    };
  }, [apiBaseUrl, token]); // reconnect when token changes (e.g., after refresh)
}

// ── Event dispatcher ──────────────────────────────────────────────────────────
function dispatchEvent(event, queryClient, handlers) {
  const { type, payload } = event;

  switch (type) {
    case 'roi.updated':
      handlers._onROIUpdated(payload);
      break;

    case 'history.updated':
      handlers._onHistoryUpdated();
      // Signal React Query to refetch history
      queryClient.invalidateQueries({ queryKey: ['history'] });
      break;

    case 'cache.hit':
      handlers._onCacheHit(payload);
      break;

    case 'user.session.updated':
      // Soft session sync — invalidate user queries
      queryClient.invalidateQueries({ queryKey: ['user'] });
      break;

    case 'consistency.violation':
      console.warn('[RealtimeEvents] Consistency violation detected:', payload);
      // Trigger soft re-fetch of the current result
      queryClient.invalidateQueries({ queryKey: ['analysis', payload?.analysis_id] });
      break;

    case 'user.plan.upgraded':
      queryClient.invalidateQueries({ queryKey: ['user'] });
      queryClient.invalidateQueries({ queryKey: ['subscription'] });
      break;

    case 'pong':
    case 'connected':
      // Control frames — no action needed
      break;

    default:
      // Unknown event — ignore silently
      break;
  }
}
