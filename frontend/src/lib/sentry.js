/**
 * STEP 3 — Sentry Integration + Observability
 */
import * as Sentry from '@sentry/react';

export function initSentry() {
  const dsn = import.meta.env.VITE_SENTRY_DSN;
  if (!dsn) {
    console.info('[Sentry] No DSN — offline mode.');
    return;
  }
  Sentry.init({
    dsn,
    environment: import.meta.env.MODE || 'development',
    release: import.meta.env.VITE_APP_VERSION || 'promptpilot@0.0.0',
    integrations: [
      Sentry.browserTracingIntegration(),
      Sentry.replayIntegration({ maskAllText: false, blockAllMedia: false }),
    ],
    tracesSampleRate: parseFloat(import.meta.env.VITE_SENTRY_TRACES_SAMPLE_RATE || (import.meta.env.PROD ? '0.1' : '1.0')),
    replaysSessionSampleRate: 0.1,
    replaysOnErrorSampleRate: 1.0,
    beforeSend(event) {
      // Exclude noisy ResizeObserver exceptions
      if (event.exception?.values?.[0]?.value?.includes('ResizeObserver')) return null;

      // Protect Sensitive Data (PII/Credentials) from headers and URLs
      if (event.request) {
        if (event.request.headers) {
          const sensitiveHeaders = ['authorization', 'x-api-key', 'cookie', 'set-cookie', 'x-tenant-id'];
          Object.keys(event.request.headers).forEach(key => {
            if (sensitiveHeaders.includes(key.toLowerCase())) {
              event.request.headers[key] = '[REDACTED]';
            }
          });
        }
        if (event.request.url) {
          event.request.url = event.request.url.replace(/(token|password|secret|key)=[^&]+/gi, '$1=[REDACTED]');
        }
      }
      return event;
    },
  });
}


export function setSentryUser(user) {
  if (user) Sentry.setUser({ id: user.id, email: user.email });
  else Sentry.setUser(null);
}

export function captureApiError(endpoint, status, message) {
  Sentry.captureException(new Error(`API Error: ${endpoint}`), {
    tags: { 'api.endpoint': endpoint, 'api.status': String(status) },
    extra: { message, endpoint, status },
  });
}

export function captureValidationError(schemaName, error) {
  Sentry.captureException(new Error(`Validation failed: ${schemaName}`), {
    tags: { 'validation.schema': schemaName },
    extra: { fields: error.flatten?.().fieldErrors, issues: error.issues?.slice(0, 5) },
    level: 'warning',
  });
}

export function captureComponentError(error, componentStack) {
  Sentry.captureException(error, {
    tags: { source: 'ErrorBoundary' },
    extra: { componentStack },
  });
}

export function trackAction(action, data) {
  Sentry.addBreadcrumb({ category: 'user-action', message: action, data, level: 'info' });
}

export async function reportWebVitals() {
  try {
    const { onCLS, onFID, onLCP, onFCP, onTTFB } = await import('web-vitals');
    const send = (m) => {
      Sentry.addBreadcrumb({
        category: 'web-vital',
        message: `${m.name}: ${m.value.toFixed(2)}`,
        data: { name: m.name, value: m.value, id: m.id },
        level: 'info',
      });
    };
    onCLS(send); onFID(send); onLCP(send); onFCP(send); onTTFB(send);
  } catch { /* web-vitals not available */ }
}

export { Sentry };
