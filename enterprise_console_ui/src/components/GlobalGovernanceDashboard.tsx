'use client';
/**
 * enterprise_console_ui/src/components/GlobalGovernanceDashboard.tsx
 * ──────────────────────────────────────────────────────────────────
 * Global governance heatmap + policy health dashboard.
 *
 * Panels:
 *  1. Policy Compliance Heatmap — per-tenant x per-policy compliance matrix
 *  2. Invariant Violation Stream — live feed of safety invariant violations
 *  3. Proof Verification Rate — rolling 1h GovernanceProof verification gauge
 *  4. Active Escalations — escalations awaiting quorum approval
 *  5. Policy Evaluation Latency — P50/P99 histogram
 *  6. Conflict Resolution Log — recent policy conflicts resolved
 */
import React, { useEffect, useState } from 'react';
import styles from './GlobalGovernanceDashboard.module.css';

// ─── Types ────────────────────────────────────────────────────────────────────
interface ComplianceCell {
  tenant_id: string;
  policy_id: string;
  compliance_pct: number;
  violations_count: number;
  last_evaluated: number;
}

interface InvariantViolation {
  id: string;
  invariant: string;
  description: string;
  severity: 'CRITICAL' | 'HIGH';
  workflow_id: string;
  tenant_id: string;
  timestamp: number;
}

interface Escalation {
  id: string;
  policy_id: string;
  reason: string;
  tenant_id: string;
  votes_for: number;
  votes_needed: number;
  created_at: number;
}

interface PolicyLatency {
  p50: number;
  p99: number;
  rate_per_sec: number;
}

interface ConflictResolution {
  id: string;
  policy_a: string;
  policy_b: string;
  resolution: string;
  winner: string;
  timestamp: number;
}

// ─── Heatmap cell ─────────────────────────────────────────────────────────────
function HeatCell({ cell }: { cell: ComplianceCell }) {
  const pct = cell.compliance_pct;
  const bg = pct >= 99 ? 'rgba(34, 197, 94, 0.15)'
           : pct >= 95 ? 'rgba(245, 158, 11, 0.15)'
           : pct >= 90 ? 'rgba(249, 115, 22, 0.15)'
           : 'rgba(239, 68, 68, 0.15)';
  const fg = pct >= 99 ? 'var(--accent-green)'
           : pct >= 95 ? 'var(--accent-yellow)'
           : 'var(--accent-red)';

  return (
    <div title={`${cell.tenant_id} × ${cell.policy_id}: ${pct.toFixed(1)}% (${cell.violations_count} violations)`}
      className={styles.heatCell}
      style={{
        background: bg,
        border: `1px solid ${fg}44`,
      }}
    >
      <div className={styles.heatPct} style={{ color: fg }}>{pct.toFixed(0)}%</div>
      {cell.violations_count > 0 && (
        <div className={styles.heatViolations} style={{ color: fg }}>{cell.violations_count}v</div>
      )}
    </div>
  );
}

// ─── Gauge ────────────────────────────────────────────────────────────────────
function RadialGauge({ value, label, color }: { value: number; label: string; color: string }) {
  const r = 30;
  const circ = 2 * Math.PI * r;
  const dasharray = circ;
  const dashoffset = circ * (1 - value / 100);

  return (
    <div className={styles.gaugeWrapper}>
      <svg width="80" height="80" viewBox="0 0 80 80">
        <circle cx="40" cy="40" r={r} fill="none" stroke="#1e293b" strokeWidth="6" />
        <circle cx="40" cy="40" r={r} fill="none" stroke={color} strokeWidth="6"
          strokeDasharray={dasharray} strokeDashoffset={dashoffset}
          strokeLinecap="round"
          transform="rotate(-90 40 40)"
          style={{ transition: 'stroke-dashoffset 1s ease' }}
        />
        <text x="40" y="45" textAnchor="middle" fontSize="13" fontWeight="700" fill={color}>
          {value.toFixed(1)}%
        </text>
      </svg>
      <div className={styles.gaugeLabel}>{label}</div>
    </div>
  );
}

// ─── Latency histogram bar ────────────────────────────────────────────────────
function LatencyBar({ label, value, max, color }: { label: string; value: number; max: number; color: string }) {
  return (
    <div className={styles.latencyBar}>
      <div className={styles.latencyInfo}>
        <span>{label}</span>
        <span className={styles.latencyVal} style={{ color }}>{value.toFixed(1)}ms</span>
      </div>
      <div className={styles.latencyTrack}>
        <div 
          className={styles.latencyFill}
          style={{
            width: `${Math.min(value / max * 100, 100)}%`,
            background: color,
          }} 
        />
      </div>
    </div>
  );
}

// ─── Section card ─────────────────────────────────────────────────────────────
function Card({ title, children, icon }: { title: string; children: React.ReactNode; icon: string }) {
  return (
    <div className={styles.card}>
      <h4 className={styles.cardTitle}>
        <span>{icon}</span>{title}
      </h4>
      {children}
    </div>
  );
}

// ─── Main Component ────────────────────────────────────────────────────────────
export default function GlobalGovernanceDashboard() {
  const [heatmap, setHeatmap]       = useState<ComplianceCell[]>([]);
  const [violations, setViolations] = useState<InvariantViolation[]>([]);
  const [escalations, setEscalations] = useState<Escalation[]>([]);
  const [proofRate, setProofRate]   = useState(99.8);
  const [latency, setLatency]       = useState<PolicyLatency>({ p50: 1.2, p99: 4.8, rate_per_sec: 1240 });
  const [conflicts, setConflicts]   = useState<ConflictResolution[]>([]);

  useEffect(() => {
    // Seed with mock data
    const tenants  = ['alpha', 'beta', 'gamma', 'delta'];
    const policies = ['rate-limit', 'data-residency', 'pii-masking', 'cost-ceiling'];
    const cells: ComplianceCell[] = [];
    for (const t of tenants) {
      for (const p of policies) {
        cells.push({
          tenant_id: t, policy_id: p,
          compliance_pct: 85 + Math.random() * 15,
          violations_count: Math.floor(Math.random() * 12),
          last_evaluated: Date.now(),
        });
      }
    }
    setHeatmap(cells);

    setEscalations([
      { id: 'e1', policy_id: 'cost-ceiling', reason: 'Budget exceeded 95% threshold',
        tenant_id: 'gamma', votes_for: 2, votes_needed: 3, created_at: Date.now() - 45000 },
      { id: 'e2', policy_id: 'data-residency', reason: 'Cross-region data access detected',
        tenant_id: 'beta', votes_for: 1, votes_needed: 3, created_at: Date.now() - 120000 },
    ]);

    setConflicts([
      { id: 'c1', policy_a: 'rate-limit-v1', policy_b: 'rate-limit-v2', resolution: 'PRECEDENCE',
        winner: 'rate-limit-v2', timestamp: Date.now() - 600000 },
      { id: 'c2', policy_a: 'pii-masking-strict', policy_b: 'pii-masking-basic', resolution: 'MOST_RESTRICTIVE',
        winner: 'pii-masking-strict', timestamp: Date.now() - 1200000 },
    ]);

    // Simulate live updates
    const interval = setInterval(() => {
      setProofRate((r) => Math.min(100, Math.max(95, r + (Math.random() - 0.5) * 0.5)));
      setLatency((l) => ({
        p50: Math.max(0.5, l.p50 + (Math.random() - 0.5) * 0.3),
        p99: Math.max(1.0, l.p99 + (Math.random() - 0.5) * 0.8),
        rate_per_sec: Math.max(500, l.rate_per_sec + (Math.random() - 0.5) * 100),
      }));

      // Occasionally add a violation
      if (Math.random() < 0.15) {
        const inv: InvariantViolation = {
          id: `v-${Date.now()}`,
          invariant: ['NO_INFINITE_LOOP', 'TOKEN_BUDGET_SANE', 'DENY_ALWAYS_SAFE'][Math.floor(Math.random() * 3)],
          description: 'Invariant check triggered during policy evaluation',
          severity: Math.random() < 0.2 ? 'CRITICAL' : 'HIGH',
          workflow_id: `wf-${Math.random().toString(36).slice(2, 8)}`,
          tenant_id: ['alpha', 'beta', 'gamma'][Math.floor(Math.random() * 3)],
          timestamp: Date.now(),
        };
        setViolations((vs) => [inv, ...vs].slice(0, 20));
      }
    }, 2500);

    return () => clearInterval(interval);
  }, []);

  const tenants  = [...new Set(heatmap.map((c) => c.tenant_id))];
  const policies = [...new Set(heatmap.map((c) => c.policy_id))];
  const avgCompliance = heatmap.length > 0
    ? heatmap.reduce((s, c) => s + c.compliance_pct, 0) / heatmap.length
    : 0;

  return (
    <div className={styles.wrapper}>

      {/* Top stats bar */}
      <div className={styles.statsBar}>
        {[
          { label: 'Avg Compliance', value: `${avgCompliance.toFixed(1)}%`, color: 'var(--accent-green)' },
          { label: 'Active Violations', value: violations.length, color: violations.length > 0 ? 'var(--accent-red)' : 'var(--accent-green)' },
          { label: 'Pending Escalations', value: escalations.length, color: escalations.length > 0 ? 'var(--accent-yellow)' : 'var(--accent-green)' },
          { label: 'Proof Rate', value: `${proofRate.toFixed(1)}%`, color: 'var(--accent-blue)' },
          { label: 'Eval TPS', value: latency.rate_per_sec.toFixed(0), color: 'var(--accent-purple)' },
        ].map(({ label, value, color }) => (
          <div key={label} className={styles.statCard}>
            <div className={styles.statValue} style={{ color }}>{value}</div>
            <div className={styles.statLabel}>{label}</div>
          </div>
        ))}
      </div>

      {/* Main grid */}
      <div className={styles.contentGrid}>

        {/* Compliance Heatmap */}
        <Card title="Policy Compliance Heatmap" icon="🗺️">
          <div style={{ display: 'grid', gridTemplateColumns: `80px repeat(${policies.length}, 1fr)`, gap: '4px' }}>
            <div />
            {policies.map((p) => (
              <div key={p} className={styles.heatmapHeader}>
                {p.split('-').slice(-1)[0]}
              </div>
            ))}
            {tenants.map((t) => (
              <React.Fragment key={t}>
                <div className={styles.tenantLabel}>{t}</div>
                {policies.map((p) => {
                  const cell = heatmap.find((c) => c.tenant_id === t && c.policy_id === p);
                  return cell ? <HeatCell key={p} cell={cell} /> : <div key={p} />;
                })}
              </React.Fragment>
            ))}
          </div>
        </Card>

        {/* Right column: Proof Rate + Latency */}
        <div style={{ display: 'grid', gap: '16px' }}>
          <Card title="Proof Verification & Eval Latency" icon="🔐">
            <div className={styles.gaugeContainer}>
              <RadialGauge value={proofRate} label="Proof Rate" color="var(--accent-green)" />
              <RadialGauge value={Math.min(100, latency.rate_per_sec / 20)} label={`${latency.rate_per_sec.toFixed(0)} TPS`} color="var(--accent-blue)" />
            </div>
            <LatencyBar label="P50 Eval Latency" value={latency.p50} max={10} color="var(--accent-blue)" />
            <LatencyBar label="P99 Eval Latency" value={latency.p99} max={10} color={latency.p99 > 5 ? 'var(--accent-yellow)' : 'var(--accent-green)'} />
          </Card>

          {/* Active Escalations */}
          <Card title="Active Escalations" icon="⚖️">
            {escalations.length === 0 ? (
              <div className={styles.emptyEscalations}>
                ✓ No pending escalations
              </div>
            ) : (
              escalations.map((e) => (
                <div key={e.id} className={styles.escalationItem}>
                  <div className={styles.escalationTitle}>{e.policy_id}</div>
                  <div className={styles.escalationReason}>{e.reason}</div>
                  <div className={styles.escalationMeta}>
                    <span>tenant: {e.tenant_id}</span>
                    <span>Votes: {e.votes_for}/{e.votes_needed}</span>
                  </div>
                  {/* Quorum progress bar */}
                  <div className={styles.quorumTrack}>
                    <div 
                      className={styles.quorumFill}
                      style={{
                        width: `${(e.votes_for / e.votes_needed) * 100}%`,
                      }} 
                    />
                  </div>
                </div>
              ))
            )}
          </Card>
        </div>
      </div>

      {/* Bottom row: Violations + Conflicts */}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px' }}>

        {/* Invariant Violations */}
        <Card title="Invariant Violation Stream" icon="🛡️">
          <div className={styles.violationsList}>
            {violations.length === 0 ? (
              <div className={styles.emptyViolations}>
                ✓ All invariants satisfied
              </div>
            ) : (
              violations.map((v) => {
                const isCritical = v.severity === 'CRITICAL';
                return (
                  <div key={v.id} className={styles.violationItem}>
                    <span 
                      className={styles.severityBadge}
                      style={{
                        background: isCritical ? 'rgba(239, 68, 68, 0.15)' : 'rgba(245, 158, 11, 0.15)',
                        color: isCritical ? 'var(--accent-red)' : 'var(--accent-yellow)',
                        border: `1px solid ${isCritical ? 'var(--accent-red)' : 'var(--accent-yellow)'}44`
                      }}
                    >
                      {v.severity}
                    </span>
                    <div className={styles.violationContent}>
                      <div className={styles.violationName}>{v.invariant}</div>
                      <div className={styles.violationMeta}>wf: {v.workflow_id} · {v.tenant_id}</div>
                    </div>
                    <span className={styles.violationTime}>
                      {Math.floor((Date.now() - v.timestamp) / 1000)}s ago
                    </span>
                  </div>
                );
              })
            )}
          </div>
        </Card>

        {/* Conflict Resolution Log */}
        <Card title="Conflict Resolution Log" icon="⚔️">
          <div className={styles.violationsList}>
            {conflicts.map((c) => (
              <div key={c.id} className={styles.conflictItem}>
                <span className={styles.conflictBadge}>CONFLICT</span>
                <div className={styles.conflictContent}>
                  <span className={styles.policyName}>{c.policy_a}</span>
                  <span className={styles.vsSpan}> vs </span>
                  <span className={styles.policyName}>{c.policy_b}</span>
                  <div className={styles.resolutionDetails}>
                    <span className={styles.resolutionLabel}>{c.resolution} → </span>
                    <span className={styles.resolutionWinner}>{c.winner}</span>
                  </div>
                </div>
                <span className={styles.conflictTime}>
                  {Math.floor((Date.now() - c.timestamp) / 60000)}m ago
                </span>
              </div>
            ))}
          </div>
        </Card>
      </div>
    </div>
  );
}
