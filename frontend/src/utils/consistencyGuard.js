/**
 * Runtime Consistency Guard — Frontend
 * ========================================
 * Detects UI ↔ backend mismatches in production and reports them.
 *
 * INVARIANT:
 *   All visible ROI values must match the backend api_value exactly.
 *   Any divergence is a consistency violation.
 *
 * BEHAVIOR:
 *   1. After each analysis fetch, extract current UI values from DOM
 *   2. Compare with api_values from the backend response
 *   3. If mismatch: log, report to backend, and trigger soft refresh
 *
 * REPORT ENDPOINT:
 *   POST /api/consistency-violation
 *   { field, ui_value, api_value, source, analysis_id, tenant_id }
 *
 * USAGE:
 *   import { consistencyGuard } from './consistencyGuard';
 *   // After display update:
 *   consistencyGuard.check({
 *     analysis_id: result.id,
 *     roi_metrics: result.roi_metrics,
 *     source: 'web',
 *   });
 */

const VIOLATION_THRESHOLD = 3;       // violations in window before alert
const VIOLATION_WINDOW_MS = 60_000;  // 1 minute window
const CHECK_DELAY_MS = 500;          // delay after render before checking

class ConsistencyGuard {
  constructor() {
    this._violations = [];
    this._apiBaseUrl = '';
    this._token = null;
  }

  /** Configure with API base URL and token getter. */
  configure(apiBaseUrl, getToken) {
    this._apiBaseUrl = apiBaseUrl;
    this._getToken = getToken;
  }

  /**
   * Schedule a consistency check after the next render cycle.
   * @param {{ analysis_id: string, roi_metrics: object, source?: string }} params
   */
  check({ analysis_id, roi_metrics, source = 'web' }) {
    if (!roi_metrics) return;
    // Delay slightly to allow DOM to settle after state updates
    setTimeout(() => this._doCheck({ analysis_id, roi_metrics, source }), CHECK_DELAY_MS);
  }

  // ── Private ────────────────────────────────────────────────────────────────

  _doCheck({ analysis_id, roi_metrics, source }) {
    const checks = [
      {
        field: 'cost_saved_usd',
        selector: '[data-testid="roi-cost-saved"]',
        apiValue: roi_metrics.cost_saved_usd,
        parse: (text) => parseFloat(text.replace(/[^0-9.]/g, '') || '0'),
      },
      {
        field: 'tokens_saved',
        selector: '[data-testid="roi-tokens-saved"]',
        apiValue: roi_metrics.tokens_saved,
        parse: (text) => parseInt(text.replace(/[^0-9]/g, '') || '0', 10),
      },
      {
        field: 'compression_pct',
        selector: '[data-testid="roi-compression-pct"]',
        apiValue: roi_metrics.compression_pct,
        parse: (text) => parseFloat(text.replace(/[^0-9.]/g, '') || '0'),
      },
    ];

    for (const { field, selector, apiValue, parse } of checks) {
      const el = document.querySelector(selector);
      if (!el) continue; // element not rendered yet — skip

      const uiValue = parse(el.textContent || '');
      const apiNum = Number(apiValue ?? 0);

      // Allow small floating point delta
      if (Math.abs(uiValue - apiNum) > 0.001) {
        this._reportViolation({ field, uiValue, apiValue: apiNum, analysis_id, source });
      }
    }
  }

  _reportViolation({ field, uiValue, apiValue, analysis_id, source }) {
    const now = Date.now();
    this._violations = this._violations.filter((t) => now - t < VIOLATION_WINDOW_MS);
    this._violations.push(now);

    console.warn(
      `[ConsistencyGuard] MISMATCH field=${field} ui=${uiValue} api=${apiValue} source=${source} analysis=${analysis_id}`
    );

    // Post to backend for monitoring
    this._postViolation({ field, uiValue, apiValue, analysis_id, source }).catch(() => {});

    // Alert if threshold exceeded
    if (this._violations.length >= VIOLATION_THRESHOLD) {
      console.error(
        `[ConsistencyGuard] ${this._violations.length} violations in 60s — triggering soft refresh`
      );
      this._triggerSoftRefresh(analysis_id);
      this._violations = []; // reset window
    }
  }

  async _postViolation({ field, uiValue, apiValue, analysis_id, source }) {
    if (!this._apiBaseUrl) return;
    try {
      const token = this._getToken?.();
      await fetch(`${this._apiBaseUrl}/api/consistency-violation`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ field, ui_value: uiValue, api_value: apiValue, analysis_id, source }),
        signal: AbortSignal.timeout(3000),
      });
    } catch {
      // Best-effort — never block the UI
    }
  }

  _triggerSoftRefresh(analysis_id) {
    // Dispatch a custom event that React components can listen to
    window.dispatchEvent(new CustomEvent('platform:consistency-refresh', {
      detail: { analysis_id },
    }));
  }
}

export const consistencyGuard = new ConsistencyGuard();
