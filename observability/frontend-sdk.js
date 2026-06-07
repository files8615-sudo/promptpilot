/**
 * observability/frontend-sdk.js
 * ==============================
 * Browser telemetry SDK for PromptPilot web frontend.
 *
 * Provides:
 *  - Web Vitals capture (LCP, FID, CLS, TTFB, INP)
 *  - JS error correlation with trace IDs
 *  - API request tracing (fetch wrapper)
 *  - WebSocket lifecycle telemetry
 *  - User session tracking
 *  - Beacon-based batched event flush
 *
 * Usage (main.jsx / index.js):
 *   import { initTelemetry } from './observability/frontend-sdk';
 *   initTelemetry({ endpoint: '/api/telemetry/ingest', orgId: 'xxx' });
 */

const SDK_VERSION = '1.0.0';
let _config = {};
let _sessionId = '';
let _queue = [];
let _flushTimer = null;

// ─────────────────────────────────────────────────────────────
// Init
// ─────────────────────────────────────────────────────────────
export function initTelemetry(config = {}) {
  _config = {
    endpoint:      config.endpoint      || '/api/telemetry/ingest',
    orgId:         config.orgId         || '',
    userId:        config.userId        || '',
    appVersion:    config.appVersion    || '',
    flushInterval: config.flushInterval || 5000,
    maxQueueSize:  config.maxQueueSize  || 100,
    debug:         config.debug         || false,
  };

  _sessionId = _generateId();

  _installErrorHandler();
  _installUnhandledRejection();
  _installWebVitals();
  _installPerformanceObserver();
  _installNavigationTracking();

  _flushTimer = setInterval(_flush, _config.flushInterval);
  window.addEventListener('beforeunload', _flushSync);
  window.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') _flushSync();
  });

  _log('Telemetry initialized', { sessionId: _sessionId, version: SDK_VERSION });
}

// ─────────────────────────────────────────────────────────────
// Error tracking
// ─────────────────────────────────────────────────────────────
function _installErrorHandler() {
  window.addEventListener('error', (event) => {
    _enqueue({
      type:       'js_error',
      message:    event.message,
      filename:   event.filename,
      lineno:     event.lineno,
      colno:      event.colno,
      stack:      event.error?.stack?.slice(0, 1024) || '',
      trace_id:   _getActiveTraceId(),
    });
  });
}

function _installUnhandledRejection() {
  window.addEventListener('unhandledrejection', (event) => {
    _enqueue({
      type:    'unhandled_rejection',
      reason:  String(event.reason)?.slice(0, 512) || '',
      stack:   event.reason?.stack?.slice(0, 1024) || '',
      trace_id: _getActiveTraceId(),
    });
  });
}

// ─────────────────────────────────────────────────────────────
// Web Vitals
// ─────────────────────────────────────────────────────────────
function _installWebVitals() {
  // Use web-vitals library if available
  if (typeof window.__WEB_VITALS_POLYFILL__ !== 'undefined') return;

  const reportVital = (name, value, id) => {
    _enqueue({ type: 'web_vital', name, value: Math.round(value), id });
  };

  try {
    // Lazy import web-vitals if bundled
    import('web-vitals').then(({ onCLS, onFID, onLCP, onTTFB, onINP }) => {
      onCLS(({ name, value, id }) => reportVital(name, value, id));
      onFID(({ name, value, id }) => reportVital(name, value, id));
      onLCP(({ name, value, id }) => reportVital(name, value, id));
      onTTFB(({ name, value, id }) => reportVital(name, value, id));
      onINP(({ name, value, id }) => reportVital(name, value, id));
    }).catch(() => _measureBasicVitals());
  } catch {
    _measureBasicVitals();
  }
}

function _measureBasicVitals() {
  if (!window.performance) return;
  const nav = performance.getEntriesByType('navigation')[0];
  if (nav) {
    _enqueue({ type: 'web_vital', name: 'TTFB',  value: Math.round(nav.responseStart - nav.requestStart) });
    _enqueue({ type: 'web_vital', name: 'DomLoad', value: Math.round(nav.domContentLoadedEventEnd) });
    _enqueue({ type: 'web_vital', name: 'Load',  value: Math.round(nav.loadEventEnd) });
  }
}

function _installPerformanceObserver() {
  if (!window.PerformanceObserver) return;

  // Largest Contentful Paint
  try {
    new PerformanceObserver((list) => {
      const entries = list.getEntries();
      const last = entries[entries.length - 1];
      if (last) _enqueue({ type: 'web_vital', name: 'LCP', value: Math.round(last.startTime) });
    }).observe({ type: 'largest-contentful-paint', buffered: true });
  } catch {}

  // Long tasks (jank detection)
  try {
    new PerformanceObserver((list) => {
      list.getEntries().forEach(entry => {
        if (entry.duration > 50) {
          _enqueue({
            type:     'long_task',
            duration: Math.round(entry.duration),
            start:    Math.round(entry.startTime),
          });
        }
      });
    }).observe({ type: 'longtask', buffered: true });
  } catch {}
}

function _installNavigationTracking() {
  // SPA route change detection via History API
  const origPush = history.pushState.bind(history);
  const origReplace = history.replaceState.bind(history);

  history.pushState = (...args) => {
    origPush(...args);
    _enqueue({ type: 'navigation', action: 'push', path: location.pathname });
  };
  history.replaceState = (...args) => {
    origReplace(...args);
    _enqueue({ type: 'navigation', action: 'replace', path: location.pathname });
  };

  window.addEventListener('popstate', () => {
    _enqueue({ type: 'navigation', action: 'popstate', path: location.pathname });
  });
}

// ─────────────────────────────────────────────────────────────
// Traced fetch wrapper
// ─────────────────────────────────────────────────────────────
export function tracedFetch(url, options = {}) {
  const correlationId = _generateId();
  const start = performance.now();

  const headers = {
    ...options.headers,
    'X-Correlation-ID': correlationId,
    'X-Session-ID':     _sessionId,
  };

  // Inject traceparent if available
  const traceparent = _getActiveTraceId();
  if (traceparent) headers['traceparent'] = traceparent;

  return fetch(url, { ...options, headers })
    .then(response => {
      const latency = Math.round(performance.now() - start);
      const traceId = response.headers.get('X-Trace-ID') || '';
      _enqueue({
        type:           'api_request',
        url:            _sanitizeUrl(url),
        method:         (options.method || 'GET').toUpperCase(),
        status:         response.status,
        latency_ms:     latency,
        correlation_id: correlationId,
        trace_id:       traceId,
      });
      return response;
    })
    .catch(err => {
      const latency = Math.round(performance.now() - start);
      _enqueue({
        type:           'api_error',
        url:            _sanitizeUrl(url),
        method:         (options.method || 'GET').toUpperCase(),
        error:          err.message?.slice(0, 256) || 'NetworkError',
        latency_ms:     latency,
        correlation_id: correlationId,
      });
      throw err;
    });
}

// ─────────────────────────────────────────────────────────────
// WebSocket telemetry wrapper
// ─────────────────────────────────────────────────────────────
export function createTracedWebSocket(url, protocols) {
  const ws = protocols ? new WebSocket(url, protocols) : new WebSocket(url);
  const connectTs = performance.now();
  let msgCount = 0;
  let reconnectCount = 0;

  _enqueue({ type: 'ws_event', event: 'connect_attempt', url: _sanitizeUrl(url) });

  ws.addEventListener('open', () => {
    _enqueue({
      type:         'ws_event',
      event:        'connected',
      url:          _sanitizeUrl(url),
      latency_ms:   Math.round(performance.now() - connectTs),
      reconnect_n:  reconnectCount,
    });
  });

  ws.addEventListener('message', () => { msgCount++; });

  ws.addEventListener('close', (ev) => {
    _enqueue({
      type:        'ws_event',
      event:       'disconnected',
      code:        ev.code,
      reason:      ev.reason?.slice(0, 128) || '',
      messages_rx: msgCount,
      lifetime_s:  Math.round((performance.now() - connectTs) / 1000),
    });
  });

  ws.addEventListener('error', () => {
    _enqueue({ type: 'ws_event', event: 'error', url: _sanitizeUrl(url) });
  });

  // Expose reconnect counter for callers
  ws._recordReconnect = () => {
    reconnectCount++;
    _enqueue({ type: 'ws_event', event: 'reconnect', attempt: reconnectCount });
  };

  return ws;
}

// ─────────────────────────────────────────────────────────────
// Event helpers
// ─────────────────────────────────────────────────────────────
export function recordCustomEvent(name, properties = {}) {
  _enqueue({ type: 'custom', name, ...properties });
}

export function recordExtensionEvent(extType, event, properties = {}) {
  _enqueue({ type: 'extension_event', ext_type: extType, event, ...properties });
}

// ─────────────────────────────────────────────────────────────
// Internal queue / flush
// ─────────────────────────────────────────────────────────────
function _enqueue(event) {
  const enriched = {
    ...event,
    ts:         new Date().toISOString(),
    session_id: _sessionId,
    org_id:     _config.orgId     || '',
    user_id:    _config.userId    || '',
    app_ver:    _config.appVersion|| '',
    sdk_ver:    SDK_VERSION,
    url:        event.url || location.pathname,
  };

  _queue.push(enriched);

  if (_config.debug) console.debug('[Telemetry]', enriched);

  if (_queue.length >= _config.maxQueueSize) _flush();
}

async function _flush() {
  if (_queue.length === 0) return;
  const batch = _queue.splice(0, _queue.length);
  try {
    await fetch(_config.endpoint, {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify({ events: batch }),
    });
  } catch (e) {
    // Re-queue on failure (max 1 retry to avoid infinite loop)
    if (batch[0]?._retry !== true) {
      _queue.unshift(...batch.map(e => ({ ...e, _retry: true })));
    }
  }
}

function _flushSync() {
  if (_queue.length === 0 || !navigator.sendBeacon) return;
  const batch = _queue.splice(0, _queue.length);
  navigator.sendBeacon(
    _config.endpoint,
    JSON.stringify({ events: batch })
  );
}

// ─────────────────────────────────────────────────────────────
// Utilities
// ─────────────────────────────────────────────────────────────
function _generateId() {
  return crypto?.randomUUID?.() ||
    ([1e7] + -1e3 + -4e3 + -8e3 + -1e11)
      .replace(/[018]/g, c =>
        (c ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))).toString(16)
      );
}

function _getActiveTraceId() {
  // If using OTel browser SDK or injected from server-side render
  return window.__OTEL_TRACE_ID__ || window.__TRACE_ID__ || '';
}

function _sanitizeUrl(url) {
  try {
    const u = new URL(url, location.origin);
    // Strip query params and auth tokens
    return `${u.pathname}`;
  } catch {
    return String(url).split('?')[0].slice(0, 256);
  }
}

function _log(...args) {
  if (_config.debug) console.log('[Telemetry]', ...args);
}
