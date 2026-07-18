/**
 * pipeline/Analytics.ts
 * ──────────────────────
 * Pipeline Performance Telemetry & ROI Tracker
 *
 * Compiles performance records, compression efficiency, cost ratios, and logs
 * telemetry points for the console dashboard.
 */
import { logStructured } from '../utils/logger';
import { useStore } from '../store';

export interface TelemetryRecord {
  traceId: string;
  intentType: string;
  latencyMs: number;
  originalTokens: number;
  optimizedTokens: number;
  reductionPercent: number;
  costSavedUsd: number;
}

export class Analytics {
  /**
   * Logs a completed pipeline run into the dashboard stats store.
   */
  logRun(record: TelemetryRecord): void {
    logStructured('info', 'analytics', 'recording optimization run telemetry', {
      traceId: record.traceId,
      savingsPercent: record.reductionPercent,
      savedUsd: record.costSavedUsd,
    });

    try {
      // Record in store
      const store = useStore.getState();
      store.recordBackendROI({
        cost_saved_usd: record.costSavedUsd,
        tokens_saved: Math.max(0, record.originalTokens - record.optimizedTokens),
        compression_pct: record.reductionPercent,
        quality_delta: 0.90, // default placeholder
        retries_avoided: 0,
        actual_cost_usd: (record.optimizedTokens / 1000) * 0.003, // approximate Claude base
      }, false);
    } catch { /* ignore if store.ts is running in node context without window */ }
  }
}

/** Singleton */
export const analytics = new Analytics();
