import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Search, Clock, Cpu, CheckCircle, XCircle, ChevronRight, Database } from 'lucide-react';
import { fetchRequests, fetchRequestDetail } from '../../lib/governanceApi';
import { DecisionTraceViewer } from './DecisionTraceViewer';

function RequestRow({ req, onSelect, selected }) {
  const cacheHit = req.cache_hit ?? false;
  const durationMs = req.total_ms ?? req.duration_ms ?? null;
  const ts = req.created_at || req.ts;
  const time = ts ? new Date(typeof ts === 'number' ? ts * 1000 : ts).toLocaleTimeString() : '—';

  return (
    <div
      onClick={() => onSelect(req)}
      className={`flex items-center gap-3 px-4 py-3 rounded-xl cursor-pointer transition-all
        hover:bg-slate-800/70 border
        ${selected ? 'bg-slate-800/80 border-violet-500/40' : 'border-transparent bg-slate-800/30'}`}
    >
      <div className="shrink-0">
        {cacheHit
          ? <Database className="w-4 h-4 text-emerald-400" />
          : <Cpu className="w-4 h-4 text-blue-400" />
        }
      </div>
      <div className="flex-1 min-w-0 space-y-0.5">
        <div className="flex items-center gap-2">
          <span className="text-xs font-mono text-slate-300 truncate max-w-[160px]">
            {req.request_id || req.id}
          </span>
          {req.task_type && (
            <span className="text-xs px-1.5 py-0.5 rounded bg-slate-700 text-slate-400">
              {req.task_type}
            </span>
          )}
        </div>
        <div className="flex items-center gap-3 text-xs text-slate-500">
          {durationMs !== null && (
            <span className="flex items-center gap-1">
              <Clock className="w-3 h-3" />{durationMs.toFixed(0)}ms
            </span>
          )}
          {req.model && <span className="text-blue-400/80">{req.model}</span>}
          {req.cost_usd !== undefined && <span className="text-amber-500/80">${req.cost_usd.toFixed(4)}</span>}
          {cacheHit && <span className="text-emerald-400 flex items-center gap-1"><CheckCircle className="w-3 h-3" />cache</span>}
          {req.safety_blocked && <span className="text-red-400 flex items-center gap-1"><XCircle className="w-3 h-3" />blocked</span>}
        </div>
      </div>
      <div className="flex items-center gap-2 text-xs text-slate-600 shrink-0">
        <span>{time}</span>
        <ChevronRight className="w-3.5 h-3.5" />
      </div>
    </div>
  );
}

export function RequestsTracePanel() {
  const [search, setSearch] = useState('');
  const [taskTypeFilter, setTaskTypeFilter] = useState('');
  const [cacheFilter, setCacheFilter] = useState(undefined);
  const [selectedId, setSelectedId] = useState(null);

  const { data, isLoading } = useQuery({
    queryKey: ['governance-requests', taskTypeFilter, cacheFilter],
    queryFn: () => fetchRequests({
      limit: 50,
      task_type: taskTypeFilter || undefined,
      cache_hit: cacheFilter,
    }),
    refetchInterval: 15000,
  });

  const { data: traceDetail, isLoading: traceLoading } = useQuery({
    queryKey: ['trace-detail', selectedId],
    queryFn: () => fetchRequestDetail(selectedId),
    enabled: !!selectedId,
  });

  const requests = data?.requests || [];
  const filtered = search
    ? requests.filter(r =>
        (r.request_id || r.id || '').includes(search) ||
        (r.task_type || '').includes(search) ||
        (r.model || '').includes(search)
      )
    : requests;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
      {/* Request list */}
      <div className="bg-slate-900 border border-slate-700/50 rounded-2xl p-5 space-y-4">
        <div>
          <h3 className="text-sm font-semibold text-white">Recent Requests</h3>
          <p className="text-xs text-slate-500 mt-0.5">Click to view decision trace</p>
        </div>

        {/* Filters */}
        <div className="flex gap-2 flex-wrap">
          <div className="relative flex-1 min-w-[140px]">
            <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-slate-500" />
            <input
              value={search}
              onChange={e => setSearch(e.target.value)}
              placeholder="Search ID, type, model…"
              className="w-full pl-8 pr-3 py-2 text-xs bg-slate-800 border border-slate-700 rounded-xl
                text-slate-300 placeholder-slate-600 outline-none focus:border-violet-500"
            />
          </div>
          <select
            value={cacheFilter === undefined ? '' : String(cacheFilter)}
            onChange={e => setCacheFilter(e.target.value === '' ? undefined : e.target.value === 'true')}
            className="text-xs bg-slate-800 border border-slate-700 rounded-xl px-3 py-2 text-slate-300 outline-none"
          >
            <option value="">All requests</option>
            <option value="true">Cache hits</option>
            <option value="false">Cache misses</option>
          </select>
        </div>

        <div className="space-y-1.5 max-h-[500px] overflow-y-auto pr-1">
          {isLoading ? (
            Array.from({ length: 5 }).map((_, i) => (
              <div key={i} className="h-14 bg-slate-800/40 rounded-xl animate-pulse" />
            ))
          ) : filtered.length === 0 ? (
            <div className="flex items-center justify-center h-24 text-slate-500 text-sm">
              No requests found
            </div>
          ) : (
            filtered.map((req, i) => (
              <RequestRow
                key={req.request_id || req.id || i}
                req={req}
                selected={selectedId === (req.request_id || req.id)}
                onSelect={r => setSelectedId(r.request_id || r.id)}
              />
            ))
          )}
        </div>
      </div>

      {/* Trace detail */}
      <div>
        {selectedId ? (
          traceLoading
            ? <div className="bg-slate-900 border border-slate-700 rounded-2xl flex items-center justify-center h-80">
                <div className="text-sm text-slate-500 animate-pulse">Loading trace…</div>
              </div>
            : <DecisionTraceViewer
                trace={traceDetail}
                onClose={() => setSelectedId(null)}
              />
        ) : (
          <div className="bg-slate-900/50 border border-dashed border-slate-700 rounded-2xl flex flex-col items-center justify-center h-80 gap-3">
            <ChevronRight className="w-8 h-8 text-slate-700" />
            <p className="text-sm text-slate-600">Select a request to view its decision trace</p>
          </div>
        )}
      </div>
    </div>
  );
}
