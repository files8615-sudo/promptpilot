/**
 * Remaining panels: Cache, Routing, Safety, DLQ, Cost, Learning, Audit
 * Each auto-refreshes independently.
 */
import { useCacheInsights, useRoutingStatus, useSafetyEvents, useDlqStatus, useCostUsage, useLearningDrift, useAuditLogs } from '../../hooks/useGovernance';
import { Panel, SectionHeader, StatCard, DataTable, Badge, ProgressBar, MiniBar, Skeleton, JsonViewer, fmt } from './GovShared';

// ── Cache Intelligence ──────────────────────────────────────────
export function CacheIntelligence() {
  const { data: d, loading } = useCacheInsights(10000);
  if (loading || !d) return <Skeleton className="h-64" />;

  const domainRows = Object.entries(d.domain_thresholds || {}).map(([domain, thresh]) => ({
    domain,
    threshold: thresh,
    label: thresh >= 0.98 ? 'Very Strict' : thresh >= 0.95 ? 'Strict' : 'Standard',
  }));

  return (
    <div className="space-y-6">
      <SectionHeader title="Cache Intelligence" sub="Semantic cache performance analytics" />
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <StatCard label="Hit Rate" value={fmt.pct(d.hit_rate)} color="emerald" icon="⚡" />
        <StatCard label="Total Hits" value={fmt.num(d.total_hits)} color="cyan" icon="✓" />
        <StatCard label="Total Misses" value={fmt.num(d.total_misses)} color="slate" icon="✗" />
        <StatCard label="Avg Similarity" value={fmt.round3(d.avg_similarity)} color="violet" icon="≈" />
        <StatCard label="False Positives" value={fmt.num(d.false_positives_estimated)} color={d.false_positives_estimated > 10 ? 'amber' : 'slate'} icon="⚠" />
        <StatCard label="Embedding Cache Hits" value={fmt.num(d.embedding_cache_hits)} color="indigo" icon="🧠" />
        <StatCard label="DB Size (keys)" value={fmt.num(d.size_estimate)} color="slate" icon="🗄" />
      </div>

      <Panel>
        <SectionHeader title="Domain Thresholds" sub="Per-domain similarity requirements" />
        <DataTable
          columns={[
            { key: 'domain', label: 'Domain' },
            {
              key: 'threshold', label: 'Threshold',
              render: v => <span className="font-mono text-indigo-300">{v}</span>
            },
            {
              key: 'label', label: 'Strictness',
              render: v => <Badge variant={v === 'Very Strict' ? 'danger' : v === 'Strict' ? 'warning' : 'info'}>{v}</Badge>
            },
          ]}
          rows={domainRows}
        />
      </Panel>
    </div>
  );
}

// ── Routing Status ──────────────────────────────────────────────
export function RoutingStatus() {
  const { data: d, loading } = useRoutingStatus(6000);
  if (loading || !d) return <Skeleton className="h-64" />;

  const modelRows = Object.entries(d.model_distribution || {}).map(([model, count]) => ({ model, count }));
  const totalReqs = modelRows.reduce((a, r) => a + r.count, 0);

  return (
    <div className="space-y-6">
      <SectionHeader title="Routing & Providers" sub="Adaptive router state" />
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <StatCard label="Current Mode" value={d.current_mode} color="indigo" icon="🧭" />
        <StatCard label="Avg Confidence" value={fmt.round2(d.confidence_avg)} color="violet" icon="📊" />
        <StatCard label="Tier Switches (1h)" value={fmt.num(d.tier_switches_1h)} color={d.oscillation_detected ? 'rose' : 'slate'} icon="🔄" />
        <StatCard label="Oscillation" value={d.oscillation_detected ? 'Detected' : 'Stable'} color={d.oscillation_detected ? 'rose' : 'emerald'} icon="〜" />
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        <Panel>
          <SectionHeader title="Model Distribution" />
          <div className="space-y-3">
            {modelRows.map(({ model, count }) => (
              <div key={model}>
                <ProgressBar
                  label={model}
                  value={count}
                  max={Math.max(totalReqs, 1)}
                  color="indigo"
                />
              </div>
            ))}
            {modelRows.length === 0 && <p className="text-slate-500 text-sm">No routing data yet.</p>}
          </div>
        </Panel>

        <Panel>
          <SectionHeader title="Provider Health" />
          <div className="space-y-2">
            {Object.entries(d.provider_health || {}).map(([provider, health]) => (
              <div key={provider} className="flex items-center justify-between py-2 border-b border-white/5">
                <span className="text-sm text-slate-300 capitalize">{provider}</span>
                <Badge variant={health === 'healthy' ? 'success' : health === 'degraded' ? 'warning' : 'danger'}>
                  {health}
                </Badge>
              </div>
            ))}
            {Object.keys(d.provider_health || {}).length === 0 && (
              <p className="text-slate-500 text-sm">No provider data available.</p>
            )}
          </div>
        </Panel>
      </div>
    </div>
  );
}

// ── Safety Panel ────────────────────────────────────────────────
export function SafetyPanel() {
  const { data: d, loading } = useSafetyEvents(10000);
  if (loading) return <Skeleton className="h-64" />;

  const events = d?.events || [];
  const FLAG_VARIANT = { injection: 'danger', jailbreak: 'danger', exfiltration: 'danger', default: 'warning' };

  return (
    <div className="space-y-6">
      <SectionHeader title="Safety Panel" sub="Interventions & security events" badge={`${d?.total || 0} total`} />
      <Panel>
        <DataTable
          columns={[
            { key: 'ts', label: 'Time', render: v => <span className="text-xs text-slate-400">{fmt.ts(v)}</span> },
            { key: 'flag', label: 'Flag', render: v => <Badge variant={FLAG_VARIANT[v] || 'warning'}>{v || 'unknown'}</Badge> },
            { key: 'request_id', label: 'Request', render: v => <span className="font-mono text-xs text-slate-400">{(v || '').slice(0, 12)}…</span> },
            { key: 'action', label: 'Action', render: v => <span className="text-xs text-slate-300">{v || '—'}</span> },
          ]}
          rows={events}
          emptyMsg="No safety events. System is clean."
        />
      </Panel>
    </div>
  );
}

// ── DLQ Reliability ─────────────────────────────────────────────
export function ReliabilityPanel() {
  const { data: d, loading } = useDlqStatus(8000);
  if (loading || !d) return <Skeleton className="h-48" />;

  const errorRows = Object.entries(d.error_types || {}).map(([type, count]) => ({ type, count }));

  return (
    <div className="space-y-6">
      <SectionHeader title="Reliability & DLQ" sub="Dead letter queue + failure classification" />
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <StatCard label="Total DLQ Depth" value={fmt.num(d.dlq_depth)} color={d.dlq_depth > 0 ? 'rose' : 'emerald'} icon="🗃" />
        <StatCard label="DLQ Fast Lane" value={fmt.num(d.dlq_fast)} color="slate" icon="⚡" />
        <StatCard label="DLQ Slow Lane" value={fmt.num(d.dlq_slow)} color="slate" icon="🐌" />
        <StatCard label="Retry Queue" value={fmt.num(d.retry_queue_depth)} color="amber" icon="🔁" />
      </div>

      <Panel>
        <SectionHeader title="Error Type Breakdown" />
        <DataTable
          columns={[
            { key: 'type', label: 'Error Type' },
            { key: 'count', label: 'Count', render: v => <span className="font-mono text-rose-300">{fmt.num(v)}</span> },
          ]}
          rows={errorRows}
          emptyMsg="No DLQ errors recorded."
        />
      </Panel>
    </div>
  );
}

// ── Cost & Budget ────────────────────────────────────────────────
export function CostBudget() {
  const { data: d, loading } = useCostUsage(10000);
  if (loading || !d) return <Skeleton className="h-48" />;

  const tierRows = Object.entries(d.tier_cost_breakdown || {}).map(([tier, cost]) => ({ tier, cost }));

  return (
    <div className="space-y-6">
      <SectionHeader title="Cost & Budget" sub="Usage and budget management" />
      <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
        <StatCard label="Cost (24h)" value={fmt.usd(d.total_cost_usd_24h)} color="emerald" icon="💵" />
        <StatCard label="Tokens (24h)" value={fmt.num(d.total_tokens_24h)} color="indigo" icon="📝" />
        <StatCard label="Avg Cost/Request" value={fmt.usd(d.cost_per_request_avg)} color="slate" icon="÷" />
        <StatCard label="Budget Used" value={fmt.pct(d.budget_utilization_pct)} color={d.budget_utilization_pct > 0.8 ? 'rose' : d.budget_utilization_pct > 0.5 ? 'amber' : 'emerald'} icon="📊" />
        <StatCard label="Suppressed Requests" value={fmt.num(d.requests_suppressed)} color="amber" icon="🚫" />
      </div>

      <Panel>
        <SectionHeader title="Budget Utilization" />
        <ProgressBar
          value={d.budget_utilization_pct || 0}
          max={1}
          label="Budget consumed"
          color={d.budget_utilization_pct > 0.8 ? 'rose' : d.budget_utilization_pct > 0.5 ? 'amber' : 'emerald'}
        />
        <div className="mt-6 space-y-3">
          <p className="text-xs text-slate-500 uppercase tracking-wider">Cost by tier</p>
          {tierRows.map(({ tier, cost }) => (
            <div key={tier} className="flex justify-between text-sm">
              <span className="text-slate-300 capitalize">{tier}</span>
              <span className="font-mono text-emerald-300">{fmt.usd(cost)}</span>
            </div>
          ))}
        </div>
      </Panel>
    </div>
  );
}

// ── Learning & Drift ─────────────────────────────────────────────
export function LearningDrift() {
  const { data: d, loading } = useLearningDrift(15000);
  if (loading || !d) return <Skeleton className="h-48" />;

  const tuningLog = d.tuning_log || [];

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Learning & Drift"
        sub="Adaptive threshold tuning and drift detection"
        badge={d.drift_detected ? '⚠ Drift Detected' : '✓ Stable'}
      />

      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <StatCard label="Sentiment Ratio" value={fmt.pct(d.sentiment_ratio)} color={d.sentiment_ratio > 0.7 ? 'emerald' : d.sentiment_ratio > 0.5 ? 'amber' : 'rose'} icon="💬" />
        <StatCard label="Thumbs Up" value={fmt.num(d.feedback_stats?.user_thumbs_up)} color="emerald" icon="👍" />
        <StatCard label="Thumbs Down" value={fmt.num(d.feedback_stats?.user_thumbs_down)} color="rose" icon="👎" />
        <StatCard label="Quality Fails" value={fmt.num(d.feedback_stats?.quality_gate_fail)} color="amber" icon="⚠" />
      </div>

      {d.drift_detected && (
        <div className="bg-rose-500/15 border border-rose-500/30 rounded-xl px-4 py-3 text-sm text-rose-300">
          ⚠ Quality drift detected — negative feedback exceeds 40%. Adaptive tuner will tighten thresholds.
        </div>
      )}

      <Panel>
        <SectionHeader title="Tuning Log" sub="Recent adaptive threshold adjustments" />
        {tuningLog.length === 0 ? (
          <p className="text-slate-500 text-sm">No tuning cycles yet. Requires ≥20 feedback signals.</p>
        ) : tuningLog.map((entry, i) => (
          <div key={i} className="py-3 border-b border-white/5 last:border-0">
            <div className="flex items-center justify-between mb-1">
              <span className="text-xs text-slate-400">{fmt.ts(entry.ts)}</span>
              <Badge variant={entry.result === 'applied' ? 'success' : 'default'}>{entry.result}</Badge>
            </div>
            <div className="text-xs text-slate-300">
              Signals: {entry.signals_count} · Adjustments: {JSON.stringify(entry.adjustments)}
            </div>
          </div>
        ))}
      </Panel>
    </div>
  );
}

// ── Audit Log ────────────────────────────────────────────────────
export function AuditLog() {
  const { data: d, loading } = useAuditLogs(30000);
  if (loading || !d) return <Skeleton className="h-48" />;

  const logs = d.audit_log || [];

  return (
    <div className="space-y-6">
      <SectionHeader title="Audit Log" sub="All policy changes with actor and timestamp" badge={`${logs.length} entries`} />
      <Panel>
        {logs.length === 0 ? (
          <p className="text-slate-500 text-sm">No policy changes recorded yet.</p>
        ) : logs.map((entry, i) => (
          <div key={i} className="py-4 border-b border-white/5 last:border-0">
            <div className="flex items-center justify-between mb-2">
              <span className="text-xs text-slate-400">{fmt.ts(entry.ts)}</span>
              <div className="flex gap-2">
                <Badge variant="info">{entry.changed_by || 'system'}</Badge>
                <Badge variant="default">{entry.old_mode} → {entry.new_mode}</Badge>
              </div>
            </div>
            <div className="grid grid-cols-3 gap-2">
              {Object.entries(entry.settings || {})
                .filter(([k]) => ['compression_cap', 'similarity_threshold', 'router_confidence_min'].includes(k))
                .map(([k, v]) => (
                  <div key={k} className="text-xs bg-white/5 rounded-lg px-2 py-1">
                    <span className="text-slate-400">{k.replace(/_/g, ' ')}: </span>
                    <span className="text-white font-mono">{typeof v === 'number' ? v.toFixed(3) : v}</span>
                  </div>
                ))}
            </div>
          </div>
        ))}
      </Panel>
    </div>
  );
}
