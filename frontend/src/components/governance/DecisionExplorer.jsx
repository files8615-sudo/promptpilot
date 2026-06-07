/**
 * Decision Explorer — Browse all request decision traces
 * Explains WHY every decision happened.
 */
import { useState } from 'react';
import { useRequests } from '../../hooks/useGovernance';
import { governanceApi } from '../../lib/governanceApi';
import { Panel, SectionHeader, DataTable, Badge, JsonViewer, Skeleton, fmt } from './GovShared';

const TIER_BADGE = { cheap: 'warning', mid: 'info', high: 'success' };
const TASK_BADGE = { code: 'violet', legal: 'danger', general: 'default', creative: 'success' };

function DecisionTraceModal({ trace, onClose }) {
  if (!trace) return null;
  const t = trace;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4" onClick={onClose}>
      <div
        className="bg-slate-900 border border-white/10 rounded-2xl w-full max-w-2xl max-h-[90vh] overflow-y-auto"
        onClick={e => e.stopPropagation()}
      >
        <div className="flex items-center justify-between p-6 border-b border-white/10">
          <div>
            <h3 className="text-white font-bold">Decision Trace</h3>
            <p className="text-xs text-slate-400 mt-0.5">{t.request_id}</p>
          </div>
          <button onClick={onClose} className="text-slate-400 hover:text-white text-xl">✕</button>
        </div>

        <div className="p-6 space-y-4">
          {/* Key decisions */}
          <div className="grid grid-cols-2 gap-3">
            {[
              ['Model Selected', t.model_selected],
              ['Tier', t.tier_used],
              ['Cache Hit', t.cache_hit ? '✓ Yes' : '✗ No'],
              ['Similarity', fmt.round3(t.similarity)],
              ['Compression', fmt.pct(t.compression_ratio)],
              ['Budget Action', t.budget_action || '—'],
              ['Complexity', t.complexity],
              ['Confidence', fmt.round2(t.confidence)],
            ].map(([label, value]) => (
              <div key={label} className="bg-white/5 rounded-xl p-3">
                <div className="text-xs text-slate-400 mb-1">{label}</div>
                <div className="text-sm text-white font-medium">{value ?? '—'}</div>
              </div>
            ))}
          </div>

          {/* Decision chain */}
          <div className="space-y-2">
            <p className="text-xs text-slate-400 uppercase tracking-wider font-medium">Decision Chain</p>
            {[
              { flag: t.router_applied, label: 'Router Applied', color: 'emerald' },
              { flag: t.cache_hit, label: 'Cache Hit', color: 'emerald' },
              { flag: t.fallback_used, label: 'Fallback Used', color: 'amber' },
              { flag: t.coherence_override, label: 'Coherence Override', color: 'violet' },
              { flag: t.policy_override, label: 'Policy Override', color: 'rose' },
            ].map(({ flag, label, color }) => (
              flag !== undefined && (
                <div key={label} className="flex items-center gap-2 text-sm">
                  <span className={`w-2 h-2 rounded-full ${flag ? `bg-${color}-400` : 'bg-slate-600'}`} />
                  <span className={flag ? 'text-white' : 'text-slate-500'}>{label}</span>
                  <span className="ml-auto text-slate-400">{flag ? 'YES' : 'NO'}</span>
                </div>
              )
            ))}
          </div>

          {/* Policy decision */}
          {t.policy_decision && (
            <div>
              <p className="text-xs text-slate-400 uppercase tracking-wider font-medium mb-2">Policy Decision</p>
              <JsonViewer data={t.policy_decision} maxHeight={200} />
            </div>
          )}

          {/* Override reasons */}
          {t.override_reasons?.length > 0 && (
            <div>
              <p className="text-xs text-slate-400 uppercase tracking-wider font-medium mb-2">Override Reasons</p>
              <div className="space-y-1">
                {t.override_reasons.map((r, i) => (
                  <div key={i} className="text-xs text-amber-300 bg-amber-500/10 rounded-lg px-3 py-1.5 border border-amber-500/20">
                    {r}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export default function DecisionExplorer() {
  const [filter, setFilter] = useState({});
  const [selected, setSelected] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const { data, loading } = useRequests(filter, 8000);

  const requests = data?.requests || [];

  const handleRowClick = async (row) => {
    setLoadingDetail(true);
    try {
      const detail = await governanceApi.getRequest(row.request_id);
      setSelected(detail);
    } catch {
      setSelected(row);
    } finally {
      setLoadingDetail(false);
    }
  };

  const columns = [
    {
      key: 'request_id', label: 'Request ID',
      render: (v) => <span className="font-mono text-xs text-indigo-300">{(v || '').slice(0, 12)}…</span>
    },
    {
      key: 'task_type', label: 'Task',
      render: (v) => <Badge variant={TASK_BADGE[v] || 'default'}>{v || '—'}</Badge>
    },
    {
      key: 'tier_used', label: 'Tier',
      render: (v) => <Badge variant={TIER_BADGE[v] || 'default'}>{v || '—'}</Badge>
    },
    {
      key: 'cache_hit', label: 'Cache',
      render: (v) => <Badge variant={v ? 'success' : 'default'}>{v ? '✓ Hit' : '✗ Miss'}</Badge>
    },
    {
      key: 'compression_ratio', label: 'Compress',
      render: (v) => <span className="text-slate-300">{fmt.pct(v)}</span>
    },
    {
      key: 'policy_override', label: 'Override',
      render: (v) => v ? <Badge variant="warning">Yes</Badge> : <span className="text-slate-500 text-xs">—</span>
    },
    {
      key: 'ts', label: 'Time',
      render: (v) => <span className="text-xs text-slate-400">{fmt.ts(v)}</span>
    },
  ];

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Decision Explorer"
        sub="Every request with full WHY explanation"
        badge={`${requests.length} requests`}
      />

      {/* Filters */}
      <div className="flex gap-3 flex-wrap">
        {['all', 'code', 'general', 'legal', 'creative'].map(t => (
          <button
            key={t}
            onClick={() => setFilter(t === 'all' ? {} : { task_type: t })}
            className={`text-xs px-3 py-1.5 rounded-lg transition-all font-medium ${
              (filter.task_type === t || (t === 'all' && !filter.task_type))
                ? 'bg-indigo-500 text-white'
                : 'bg-white/5 text-slate-400 hover:bg-white/10'
            }`}
          >
            {t}
          </button>
        ))}
        <button
          onClick={() => setFilter({ cache_hit: true })}
          className={`text-xs px-3 py-1.5 rounded-lg transition-all font-medium ${
            filter.cache_hit === true ? 'bg-emerald-500 text-white' : 'bg-white/5 text-slate-400 hover:bg-white/10'
          }`}
        >
          Cache hits only
        </button>
      </div>

      <Panel>
        {loading ? (
          <div className="space-y-3">
            {[...Array(5)].map((_, i) => <Skeleton key={i} className="h-10" />)}
          </div>
        ) : (
          <DataTable
            columns={columns}
            rows={requests}
            onRowClick={handleRowClick}
            emptyMsg="No requests found. Run an analysis to see traces here."
          />
        )}
        {loadingDetail && (
          <div className="text-center py-4 text-slate-400 text-sm">Loading trace…</div>
        )}
      </Panel>

      {selected && (
        <DecisionTraceModal trace={selected} onClose={() => setSelected(null)} />
      )}
    </div>
  );
}
