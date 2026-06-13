/**
 * Alert engine — evaluates governance data and emits structured alerts.
 * Runs client-side so the UI can show banners without a dedicated alerting service.
 */

export const SEVERITY = {
  CRITICAL: 'critical',
  WARNING:  'warning',
  INFO:     'info',
};

/**
 * Evaluate all data blobs and return a flat list of active alerts.
 * @param {{ overview, dlq, safety, routing, cost }} data
 * @returns {Alert[]}
 */
export function evaluateAlerts({ overview = {}, dlq = {}, safety = {}, routing = {}, cost = {} }) {
  const alerts = [];
  const now = Date.now();

  // ── DLQ growth ──────────────────────────────────────────────
  const dlqDepth = overview?.metrics?.dlq_depth ?? dlq?.total_depth ?? 0;
  if (dlqDepth >= 100) {
    alerts.push({
      id: 'dlq-critical',
      severity: SEVERITY.CRITICAL,
      category: 'DLQ',
      title: 'DLQ Critical',
      message: `Dead Letter Queue has ${dlqDepth} items. Investigate processing failures immediately.`,
      value: dlqDepth,
      threshold: 100,
      ts: now,
    });
  } else if (dlqDepth >= 20) {
    alerts.push({
      id: 'dlq-warning',
      severity: SEVERITY.WARNING,
      category: 'DLQ',
      title: 'DLQ Growing',
      message: `Dead Letter Queue has ${dlqDepth} items. Monitor for escalation.`,
      value: dlqDepth,
      threshold: 20,
      ts: now,
    });
  }

  // ── Billing anomalies ────────────────────────────────────────
  const suppRate = overview?.metrics?.budget_suppression_rate ?? 0;
  if (suppRate > 0.25) {
    alerts.push({
      id: 'billing-anomaly',
      severity: SEVERITY.WARNING,
      category: 'Billing',
      title: 'High Budget Suppression',
      message: `${(suppRate * 100).toFixed(1)}% of requests are being suppressed due to budget limits.`,
      value: suppRate,
      threshold: 0.25,
      ts: now,
    });
  }

  const costAnomaly = cost?.anomaly_detected ?? false;
  if (costAnomaly) {
    alerts.push({
      id: 'cost-anomaly',
      severity: SEVERITY.CRITICAL,
      category: 'Billing',
      title: 'Cost Anomaly Detected',
      message: `Unusual cost spike detected. Current burn rate exceeds expected 2σ threshold.`,
      value: cost?.current_rate_usd,
      ts: now,
    });
  }

  // ── Routing instability ──────────────────────────────────────
  const stabilityChanges = overview?.stability_limiter?.ROUTING_SHIFT?.last_1m ?? 0;
  if (stabilityChanges >= 4) {
    alerts.push({
      id: 'routing-instability',
      severity: SEVERITY.WARNING,
      category: 'Routing',
      title: 'Routing Instability',
      message: `${stabilityChanges} routing shifts in the last minute. Stability limiter is active.`,
      value: stabilityChanges,
      threshold: 4,
      ts: now,
    });
  }

  const routerConfidence = routing?.current_confidence ?? 1.0;
  if (routerConfidence < 0.4) {
    alerts.push({
      id: 'routing-low-confidence',
      severity: SEVERITY.WARNING,
      category: 'Routing',
      title: 'Low Router Confidence',
      message: `Adaptive router confidence is ${(routerConfidence * 100).toFixed(0)}%. Routing decisions may be unreliable.`,
      value: routerConfidence,
      threshold: 0.4,
      ts: now,
    });
  }

  // ── Safety spikes ────────────────────────────────────────────
  const safetyCount = overview?.metrics?.safety_interventions_24h ?? 0;
  if (safetyCount >= 50) {
    alerts.push({
      id: 'safety-spike',
      severity: SEVERITY.CRITICAL,
      category: 'Safety',
      title: 'Safety Spike',
      message: `${safetyCount} safety interventions in 24h. Possible adversarial campaign in progress.`,
      value: safetyCount,
      threshold: 50,
      ts: now,
    });
  } else if (safetyCount >= 10) {
    alerts.push({
      id: 'safety-elevated',
      severity: SEVERITY.WARNING,
      category: 'Safety',
      title: 'Elevated Safety Events',
      message: `${safetyCount} safety interventions in 24h. Review safety event log.`,
      value: safetyCount,
      threshold: 10,
      ts: now,
    });
  }

  // ── Degradation mode ─────────────────────────────────────────
  if (overview?.degradation?.degraded === true) {
    alerts.push({
      id: 'degraded-mode',
      severity: SEVERITY.CRITICAL,
      category: 'System',
      title: 'System Degraded',
      message: 'Redis is unavailable. Cache, adaptive routing, and tuning are suspended. Running on safe defaults.',
      ts: now,
    });
  }

  // ── Cache hit rate ───────────────────────────────────────────
  const cacheHit = overview?.metrics?.cache_hit_rate ?? 1.0;
  if (cacheHit < 0.2 && (overview?.metrics?.dlq_depth ?? 0) === 0) {
    alerts.push({
      id: 'cache-low',
      severity: SEVERITY.INFO,
      category: 'Cache',
      title: 'Low Cache Hit Rate',
      message: `Cache hit rate is ${(cacheHit * 100).toFixed(1)}%. Consider lowering similarity threshold.`,
      value: cacheHit,
      threshold: 0.2,
      ts: now,
    });
  }

  return alerts.sort((a, b) => {
    const order = { critical: 0, warning: 1, info: 2 };
    return order[a.severity] - order[b.severity];
  });
}
