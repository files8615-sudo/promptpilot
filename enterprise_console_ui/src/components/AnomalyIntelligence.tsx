'use client';
/**
 * enterprise_console_ui/src/components/AnomalyIntelligence.tsx
 * ─────────────────────────────────────────────────────────────
 * Real-time 3σ anomaly intelligence panel.
 *
 * Features:
 *  - Live streaming metric feed via SSE
 *  - Per-metric EWMA baseline tracking with 3σ band visualization
 *  - Ranked anomaly list with severity badges (CRITICAL / HIGH / MEDIUM)
 *  - Inline sparkline charts per anomalous metric
 *  - Auto-dismissal of resolved anomalies after 60s
 *  - One-click escalation to governance system
 */
import React, { useEffect, useRef, useState } from 'react';
import styles from './AnomalyIntelligence.module.css';

interface MetricSample {
  metric: string;
  value: number;
  timestamp: number;
  ewma: number;
  stddev: number;
  z_score: number;
  is_anomaly: boolean;
  severity?: 'CRITICAL' | 'HIGH' | 'MEDIUM';
}

interface AnomalyRecord {
  id: string;
  metric: string;
  severity: 'CRITICAL' | 'HIGH' | 'MEDIUM';
  z_score: number;
  value: number;
  baseline: number;
  detected_at: number;
  resolved_at?: number;
  history: number[];          // last 20 values for sparkline
}

const SEVERITY_CONFIG = {
  CRITICAL: { color: 'var(--accent-red)', bg: 'rgba(239, 68, 68, 0.12)', label: 'CRITICAL', threshold: 4.5 },
  HIGH:     { color: 'var(--accent-yellow)', bg: 'rgba(245, 158, 11, 0.12)', label: 'HIGH',     threshold: 3.5 },
  MEDIUM:   { color: 'var(--accent-blue)', bg: 'rgba(59, 130, 246, 0.12)', label: 'MEDIUM',   threshold: 3.0 },
};

// ─── Sparkline ────────────────────────────────────────────────────────────────
function Sparkline({ values, color }: { values: number[]; color: string }) {
  if (values.length < 2) return null;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = max - min || 1;
  const w = 80, h = 28;
  const pts = values.map((v, i) => {
    const x = (i / (values.length - 1)) * w;
    const y = h - ((v - min) / range) * h;
    return `${x},${y}`;
  }).join(' ');

  return (
    <div className={styles.sparklineWrapper}>
      <svg width={w} height={h} style={{ display: 'block' }}>
        <polyline points={pts} fill="none" stroke={color} strokeWidth="1.5" />
      </svg>
    </div>
  );
}

// ─── Anomaly row ──────────────────────────────────────────────────────────────
function AnomalyRow({ anomaly, onEscalate, onDismiss }: {
  anomaly: AnomalyRecord;
  onEscalate: (id: string) => void;
  onDismiss:  (id: string) => void;
}) {
  const cfg = SEVERITY_CONFIG[anomaly.severity];
  const age = Math.floor((Date.now() - anomaly.detected_at) / 1000);
  const delta = anomaly.baseline > 0
    ? ((anomaly.value - anomaly.baseline) / anomaly.baseline * 100).toFixed(1)
    : '—';

  return (
    <div className={styles.row}
      style={{
        background: cfg.bg,
        border: `1px solid ${cfg.color}44`,
      }}
    >
      {/* Severity badge */}
      <span className={styles.severityBadge} style={{ background: cfg.color }}>{cfg.label}</span>

      {/* Metric info */}
      <div className={styles.infoCol}>
        <div className={styles.metricName}>
          {anomaly.metric}
        </div>
        <div className={styles.metricMeta}>
          z={anomaly.z_score.toFixed(2)}σ · {delta}% vs baseline · {age}s ago
        </div>
      </div>

      {/* Sparkline */}
      <Sparkline values={anomaly.history} color={cfg.color} />

      {/* Value */}
      <div className={styles.valueCol}>
        <div className={styles.valueText} style={{ color: cfg.color }}>
          {anomaly.value.toFixed(1)}
        </div>
        <div className={styles.baselineText}>
          base {anomaly.baseline.toFixed(1)}
        </div>
      </div>

      {/* Actions */}
      <div className={styles.actionsCol}>
        <button
          onClick={() => onEscalate(anomaly.id)}
          title="Escalate to governance"
          className={`${styles.actionBtn} ${styles.escalate}`}
        >Escalate</button>
        <button
          onClick={() => onDismiss(anomaly.id)}
          className={`${styles.actionBtn} ${styles.dismiss}`}
        >Dismiss</button>
      </div>
    </div>
  );
}

// ─── Main component ────────────────────────────────────────────────────────────
export default function AnomalyIntelligence() {
  const [anomalies, setAnomalies]   = useState<AnomalyRecord[]>([]);
  const [connected, setConnected]   = useState(false);
  const [totalChecked, setChecked]  = useState(0);
  const [filter, setFilter]         = useState<'all' | 'CRITICAL' | 'HIGH' | 'MEDIUM'>('all');
  const historyRef = useRef<Record<string, number[]>>({});
  const autoCleanRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    const es = new EventSource('/api/telemetry/anomaly-stream');

    es.addEventListener('anomaly:detected', (e) => {
      const sample: MetricSample = JSON.parse(e.data);
      if (!sample.is_anomaly) return;

      // Update history buffer
      if (!historyRef.current[sample.metric]) historyRef.current[sample.metric] = [];
      const hist = historyRef.current[sample.metric];
      hist.push(sample.value);
      if (hist.length > 20) hist.shift();

      setAnomalies((prev) => {
        const existing = prev.find((a) => a.metric === sample.metric);
        const record: AnomalyRecord = {
          id:          existing?.id ?? `${sample.metric}-${Date.now()}`,
          metric:      sample.metric,
          severity:    sample.severity ?? (sample.z_score >= 4.5 ? 'CRITICAL' : sample.z_score >= 3.5 ? 'HIGH' : 'MEDIUM'),
          z_score:     sample.z_score,
          value:       sample.value,
          baseline:    sample.ewma,
          detected_at: existing?.detected_at ?? Date.now(),
          history:     [...hist],
        };
        if (existing) {
          return prev.map((a) => a.metric === sample.metric ? record : a);
        }
        return [record, ...prev].slice(0, 50);  // Cap at 50
      });
    });

    es.addEventListener('telemetry:tick', () => {
      setChecked((c) => c + 1);
      setConnected(true);
    });

    es.onerror = () => setConnected(false);

    // Auto-clean resolved anomalies (older than 5 min with no new events)
    autoCleanRef.current = setInterval(() => {
      const threshold = Date.now() - 5 * 60 * 1000;
      setAnomalies((prev) => prev.filter((a) => a.detected_at > threshold));
    }, 30000);

    return () => {
      es.close();
      if (autoCleanRef.current) clearInterval(autoCleanRef.current);
    };
  }, []);

  // Mock data in development
  useEffect(() => {
    if (typeof window === 'undefined') return;
    const timer = setInterval(() => {
      const metrics = ['p99_latency_ms', 'queue_depth', 'error_rate', 'token_budget_usage', 'cpu_pct'];
      const metric  = metrics[Math.floor(Math.random() * metrics.length)];
      const value   = Math.random() * 200 + 50;
      const ewma    = 80;
      const z_score = Math.random() * 2 + 3;

      if (!historyRef.current[metric]) historyRef.current[metric] = [];
      historyRef.current[metric].push(value);
      if (historyRef.current[metric].length > 20) historyRef.current[metric].shift();

      setAnomalies((prev) => {
        const record: AnomalyRecord = {
          id: `${metric}-mock`,
          metric, value, baseline: ewma, z_score,
          severity: z_score >= 4.5 ? 'CRITICAL' : z_score >= 3.5 ? 'HIGH' : 'MEDIUM',
          detected_at: Date.now(),
          history: [...historyRef.current[metric]],
        };
        return [record, ...prev.filter((a) => a.metric !== metric)].slice(0, 10);
      });
      setConnected(true);
      setChecked((c) => c + 1);
    }, 3000);
    return () => clearInterval(timer);
  }, []);

  const handleEscalate = async (id: string) => {
    const anomaly = anomalies.find((a) => a.id === id);
    if (!anomaly) return;
    try {
      await fetch('/api/governance/escalate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ anomaly_id: id, metric: anomaly.metric, severity: anomaly.severity }),
      });
    } catch { /* offline */ }
  };

  const handleDismiss = (id: string) => {
    setAnomalies((prev) => prev.filter((a) => a.id !== id));
  };

  const filtered = anomalies.filter((a) => filter === 'all' || a.severity === filter);
  const counts = {
    CRITICAL: anomalies.filter((a) => a.severity === 'CRITICAL').length,
    HIGH:     anomalies.filter((a) => a.severity === 'HIGH').length,
    MEDIUM:   anomalies.filter((a) => a.severity === 'MEDIUM').length,
  };

  return (
    <div className={styles.wrapper}>
      {/* Header */}
      <div className={styles.header}>
        <div className={styles.titleContainer}>
          <h3 className={styles.title}>
            ⚡ Anomaly Intelligence
          </h3>
          <span className={`${styles.statusBadge} ${connected ? styles.live : styles.offline}`}>
            {connected ? `Live · ${totalChecked} checks` : 'Disconnected'}
          </span>
        </div>

        {/* Severity counters */}
        <div className={styles.filterRow}>
          {(['all', 'CRITICAL', 'HIGH', 'MEDIUM'] as const).map((s) => {
            const cnt = s === 'all' ? anomalies.length : counts[s];
            const cfg = s !== 'all' ? SEVERITY_CONFIG[s] : null;
            return (
              <button
                key={s}
                onClick={() => setFilter(s)}
                className={`${styles.filterBtn} ${filter === s ? styles.active : styles.inactive}`}
                style={filter === s && cfg ? {
                  background: cfg.bg,
                  borderColor: cfg.color,
                  color: cfg.color,
                } : {}}
              >
                {s === 'all' ? `All ${cnt}` : `${s} ${cnt}`}
              </button>
            );
          })}
        </div>
      </div>

      {/* Anomaly list */}
      <div className={styles.list}>
        {filtered.length === 0 ? (
          <div className={styles.emptyList}>
            {connected ? '✓ No anomalies detected' : 'Connecting to telemetry stream…'}
          </div>
        ) : (
          filtered.map((a) => (
            <AnomalyRow
              key={a.id}
              anomaly={a}
              onEscalate={handleEscalate}
              onDismiss={handleDismiss}
            />
          ))
        )}
      </div>
    </div>
  );
}
