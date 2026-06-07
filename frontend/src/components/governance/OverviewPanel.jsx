/**
 * Overview Panel — System Health Snapshot
 * Auto-refreshes every 5s.
 */
import { useOverview } from '../../hooks/useGovernance';
import { StatCard, Panel, SectionHeader, StatusDot, ProgressBar, Skeleton, Badge, fmt } from './GovShared';

const MODE_COLORS = { QUALITY: 'violet', BALANCED: 'indigo', COST_SAVER: 'amber' };
const MODE_BADGE = { QUALITY: 'info', BALANCED: 'info', COST_SAVER: 'warning' };

export default function OverviewPanel() {
  const { data, loading, error } = useOverview(5000);

  if (loading) return (
    <div className="space-y-4">
      <Skeleton className="h-8 w-48" />
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        {[...Array(8)].map((_, i) => <Skeleton key={i} className="h-28" />)}
      </div>
    </div>
  );

  if (error) return (
    <Panel className="border-rose-500/30">
      <p className="text-rose-400 text-sm">⚠ Overview unavailable: {error}</p>
    </Panel>
  );

  const m = data?.metrics || {};
  const p = data?.policy || {};
  const fb = data?.feedback || {};
  const mode = p.mode || 'BALANCED';

  return (
    <div className="space-y-6">
      {/* Header row */}
      <div className="flex items-center gap-3">
        <StatusDot status={data?.status === 'healthy' ? 'healthy' : 'degraded'} />
        <span className="text-white font-semibold capitalize">{data?.status || 'unknown'}</span>
        <Badge variant={MODE_BADGE[mode]}>{mode}</Badge>
        <span className="ml-auto text-xs text-slate-500">Auto-refresh 5s</span>
      </div>

      {/* Stats grid */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <StatCard
          label="Cache Hit Rate"
          value={fmt.pct(m.cache_hit_rate)}
          sub="Semantic cache"
          color="emerald"
          icon="⚡"
        />
        <StatCard
          label="DLQ Depth"
          value={fmt.num(m.dlq_depth)}
          sub="Unprocessed failures"
          color={m.dlq_depth > 10 ? 'rose' : 'slate'}
          icon="🗃"
        />
        <StatCard
          label="Safety Interventions"
          value={fmt.num(m.safety_interventions_24h)}
          sub="Last 24 hours"
          color={m.safety_interventions_24h > 5 ? 'amber' : 'slate'}
          icon="🛡"
        />
        <StatCard
          label="Feedback Signals"
          value={fmt.num(m.feedback_signals_1h)}
          sub="Last hour"
          color="indigo"
          icon="💬"
        />
        <StatCard
          label="Compression Cap"
          value={fmt.pct(p.compression_cap)}
          sub="Current policy cap"
          color={MODE_COLORS[mode]}
          icon="🗜"
        />
        <StatCard
          label="Similarity Threshold"
          value={fmt.round3(p.similarity_threshold)}
          sub="Cache match threshold"
          color="cyan"
          icon="🔍"
        />
        <StatCard
          label="Router Confidence Min"
          value={fmt.round2(p.router_confidence_min)}
          sub="Routing gate"
          color="violet"
          icon="🧭"
        />
        <StatCard
          label="Budget Suppression"
          value={fmt.pct(m.budget_suppression_rate)}
          sub="Requests suppressed"
          color={m.budget_suppression_rate > 0.1 ? 'amber' : 'slate'}
          icon="💰"
        />
      </div>

      {/* Policy config quick view */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <Panel>
          <SectionHeader title="Policy Settings" sub="Active control plane configuration" />
          <div className="space-y-3">
            <ProgressBar value={p.compression_cap || 0} max={1} label="Compression Cap" color={p.compression_cap > 0.35 ? 'amber' : 'emerald'} />
            <ProgressBar value={p.similarity_threshold || 0} max={1} label="Similarity Threshold" color="indigo" />
            <ProgressBar value={p.router_confidence_min || 0} max={1} label="Router Confidence Min" color="violet" />
          </div>
        </Panel>
        <Panel>
          <SectionHeader title="Feedback Summary" sub="Self-learning signal snapshot" />
          <div className="space-y-2">
            {Object.entries(fb).slice(0, 6).map(([k, v]) => (
              <div key={k} className="flex items-center justify-between text-sm">
                <span className="text-slate-400 capitalize">{k.replace(/_/g, ' ')}</span>
                <span className="text-white font-mono">{fmt.num(v)}</span>
              </div>
            ))}
            {Object.keys(fb).length === 0 && (
              <p className="text-slate-500 text-sm">No feedback signals yet.</p>
            )}
          </div>
        </Panel>
      </div>
    </div>
  );
}
