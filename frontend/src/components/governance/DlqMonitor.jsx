import React from 'react';
import { AlertTriangle, CheckCircle, Clock, Inbox } from 'lucide-react';

function DepthBar({ value, max, color }) {
  const pct = Math.min(100, (value / Math.max(max, 1)) * 100);
  return (
    <div className="h-2 bg-slate-800 rounded-full overflow-hidden">
      <div
        className={`h-full rounded-full transition-all duration-500 ${color}`}
        style={{ width: `${pct}%` }}
      />
    </div>
  );
}

function QueueCard({ name, depth, errors = [], errorRate, lastProcessedAt, capacity = 200 }) {
  const critical = depth >= 100;
  const warning = depth >= 20;
  const color = critical ? 'bg-red-500' : warning ? 'bg-amber-500' : 'bg-emerald-500';
  const lastTs = lastProcessedAt
    ? new Date(typeof lastProcessedAt === 'number' ? lastProcessedAt * 1000 : lastProcessedAt)
        .toLocaleTimeString()
    : 'never';

  return (
    <div className={`bg-slate-800/50 border rounded-xl p-4 space-y-3 transition-all
      ${critical ? 'border-red-500/40' : warning ? 'border-amber-500/30' : 'border-slate-700/40'}`}
    >
      <div className="flex items-center justify-between">
        <span className="text-sm font-medium text-slate-200">{name}</span>
        <div className="flex items-center gap-2">
          {critical && <AlertTriangle className="w-4 h-4 text-red-400" />}
          {!critical && !warning && depth === 0 && <CheckCircle className="w-4 h-4 text-emerald-400" />}
          <span className={`text-xl font-bold ${critical ? 'text-red-400' : warning ? 'text-amber-400' : 'text-white'}`}>
            {depth}
          </span>
        </div>
      </div>

      <DepthBar value={depth} max={capacity} color={color} />

      <div className="flex items-center gap-4 text-xs text-slate-500 flex-wrap">
        <span className="flex items-center gap-1">
          <Clock className="w-3 h-3" />
          Last: {lastTs}
        </span>
        {errorRate !== undefined && (
          <span className={errorRate > 0.1 ? 'text-red-400' : ''}>
            Error rate: {(errorRate * 100).toFixed(1)}%
          </span>
        )}
        <span className="ml-auto">{depth}/{capacity} cap</span>
      </div>

      {errors.length > 0 && (
        <div className="space-y-1 pt-1">
          <p className="text-xs text-slate-500 font-medium">Top errors</p>
          {errors.slice(0, 3).map((e, i) => (
            <div key={i} className="text-xs text-red-400/80 bg-red-950/20 px-2 py-1 rounded font-mono truncate">
              {typeof e === 'string' ? e : JSON.stringify(e)}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function DlqMonitor({ dlqData = {} }) {
  const queues = dlqData.queues || [
    {
      name: 'dlq:fast',
      depth: dlqData.fast_depth ?? dlqData.dlq_fast ?? 0,
      errorRate: dlqData.fast_error_rate,
      lastProcessedAt: dlqData.fast_last_processed,
      errors: dlqData.fast_errors || [],
    },
    {
      name: 'dlq:slow',
      depth: dlqData.slow_depth ?? dlqData.dlq_slow ?? 0,
      errorRate: dlqData.slow_error_rate,
      lastProcessedAt: dlqData.slow_last_processed,
      errors: dlqData.slow_errors || [],
    },
  ];

  const totalDepth = dlqData.total_depth ?? queues.reduce((s, q) => s + (q.depth || 0), 0);
  const critical = totalDepth >= 100;
  const warning = totalDepth >= 20;

  return (
    <div className="bg-slate-900 border border-slate-700/50 rounded-2xl p-5 space-y-4">
      <div className="flex items-start justify-between">
        <div>
          <h3 className="text-sm font-semibold text-white flex items-center gap-2">
            <Inbox className="w-4 h-4 text-blue-400" />
            DLQ Monitor
          </h3>
          <p className="text-xs text-slate-500 mt-0.5">Dead Letter Queue depth & errors</p>
        </div>
        <div className="text-right">
          <div className={`text-2xl font-bold ${critical ? 'text-red-400' : warning ? 'text-amber-400' : 'text-emerald-400'}`}>
            {totalDepth}
          </div>
          <div className="text-xs text-slate-500">total items</div>
        </div>
      </div>

      {(critical || warning) && (
        <div className={`flex items-center gap-2 px-3 py-2 rounded-lg text-xs
          ${critical ? 'bg-red-950/50 border border-red-500/30 text-red-300' : 'bg-amber-950/40 border border-amber-500/30 text-amber-300'}`}>
          <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
          {critical ? 'Critical: DLQ depth exceeds 100. Immediate investigation required.' : 'Warning: DLQ growing. Monitor closely.'}
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        {queues.map((q, i) => <QueueCard key={i} {...q} />)}
      </div>

      {dlqData.error_classification && (
        <div className="space-y-2">
          <p className="text-xs font-medium text-slate-400">Error Classification</p>
          <div className="space-y-1.5">
            {Object.entries(dlqData.error_classification).map(([type, count]) => (
              <div key={type} className="flex items-center gap-2 text-xs">
                <span className="text-slate-400 w-40 truncate">{type}</span>
                <div className="flex-1 h-1.5 bg-slate-800 rounded-full overflow-hidden">
                  <div
                    className="h-full bg-red-500/60 rounded-full"
                    style={{ width: `${Math.min(100, (count / Math.max(totalDepth, 1)) * 100)}%` }}
                  />
                </div>
                <span className="text-slate-500 w-8 text-right">{count}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
