import React, { useState } from 'react';
import { ChevronRight, ChevronDown, Clock, Cpu, Layers, CheckCircle, XCircle, Zap, Database } from 'lucide-react';

function StepBadge({ type }) {
  const map = {
    cache_hit:   'bg-emerald-500/20 text-emerald-300 border-emerald-500/30',
    cache_miss:  'bg-slate-500/20 text-slate-400 border-slate-500/30',
    policy:      'bg-violet-500/20 text-violet-300 border-violet-500/30',
    routing:     'bg-blue-500/20 text-blue-300 border-blue-500/30',
    compression: 'bg-amber-500/20 text-amber-300 border-amber-500/30',
    llm_call:    'bg-fuchsia-500/20 text-fuchsia-300 border-fuchsia-500/30',
    safety:      'bg-red-500/20 text-red-300 border-red-500/30',
    budget:      'bg-orange-500/20 text-orange-300 border-orange-500/30',
  };
  const label = type?.replace(/_/g, ' ') || 'step';
  const cls = map[type] || 'bg-slate-500/20 text-slate-400 border-slate-500/30';
  return <span className={`text-xs px-2 py-0.5 rounded-md border ${cls} font-mono capitalize`}>{label}</span>;
}

function TraceStep({ step, depth = 0 }) {
  const [open, setOpen] = useState(depth < 1);
  const hasChildren = step.children?.length > 0;
  const ms = step.duration_ms ?? step.elapsed_ms ?? null;
  return (
    <div className={depth > 0 ? 'ml-5 border-l border-slate-700/50 pl-3' : ''}>
      <div
        className="flex items-start gap-2 py-2 px-3 rounded-lg hover:bg-slate-800/50 transition-colors cursor-pointer"
        onClick={() => hasChildren && setOpen(o => !o)}
      >
        <div className="mt-0.5 text-slate-500 shrink-0">
          {hasChildren ? (open ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />) : <div className="w-3.5 h-3.5 flex items-center"><div className="w-1.5 h-1.5 rounded-full bg-slate-600" /></div>}
        </div>
        <div className="flex-1 min-w-0 space-y-1">
          <div className="flex items-center gap-2 flex-wrap">
            <StepBadge type={step.type || step.stage} />
            <span className="text-sm text-slate-200 font-medium truncate">{step.label || step.description || step.type}</span>
            {step.outcome === 'hit' && <CheckCircle className="w-3.5 h-3.5 text-emerald-400" />}
            {(step.outcome === 'miss' || step.blocked) && <XCircle className="w-3.5 h-3.5 text-red-400" />}
          </div>
          <div className="flex items-center gap-4 text-xs text-slate-500 flex-wrap">
            {ms !== null && <span className="flex items-center gap-1"><Clock className="w-3 h-3" />{ms.toFixed(1)}ms</span>}
            {step.model && <span className="flex items-center gap-1"><Cpu className="w-3 h-3" />{step.model}</span>}
            {step.similarity !== undefined && <span className="flex items-center gap-1"><Layers className="w-3 h-3" />sim={step.similarity.toFixed(3)}</span>}
            {step.tokens_used !== undefined && <span className="flex items-center gap-1"><Zap className="w-3 h-3" />{step.tokens_used} tok</span>}
            {step.cost_usd !== undefined && <span className="text-amber-500">${step.cost_usd.toFixed(4)}</span>}
          </div>
          {step.reason && <p className="text-xs text-slate-400 italic">&ldquo;{step.reason}&rdquo;</p>}
          {step.error && <p className="text-xs text-red-400 font-mono bg-red-950/30 px-2 py-1 rounded">{step.error}</p>}
        </div>
      </div>
      {open && hasChildren && <div className="mt-1 space-y-0.5">{step.children.map((c, i) => <TraceStep key={i} step={c} depth={depth + 1} />)}</div>}
    </div>
  );
}

export function DecisionTraceViewer({ trace, onClose }) {
  if (!trace) return null;
  const steps = trace.steps || trace.pipeline_steps || trace.decision_steps || [];
  const totalMs = trace.total_ms ?? trace.duration_ms ?? null;
  const cacheHit = trace.cache_hit ?? steps.some(s => s.type === 'cache_hit' && s.outcome === 'hit');
  return (
    <div className="bg-slate-900 border border-slate-700 rounded-2xl flex flex-col h-full max-h-[80vh] overflow-hidden">
      <div className="flex items-center justify-between px-5 py-4 border-b border-slate-700/50">
        <div className="space-y-0.5">
          <h3 className="text-sm font-semibold text-white">Decision Trace</h3>
          <div className="flex items-center gap-3 text-xs text-slate-400 flex-wrap">
            <span className="font-mono truncate max-w-xs">{trace.request_id || trace.id}</span>
            {totalMs !== null && <span>{totalMs.toFixed(0)}ms</span>}
            {cacheHit && <span className="text-emerald-400 flex items-center gap-1"><CheckCircle className="w-3 h-3" />Cache hit</span>}
            {trace.model && <span className="text-blue-400">{trace.model}</span>}
            {trace.cost_usd !== undefined && <span className="text-amber-400">${trace.cost_usd.toFixed(4)}</span>}
          </div>
        </div>
        {onClose && <button onClick={onClose} className="text-slate-500 hover:text-white transition-colors">✕</button>}
      </div>
      {trace.policy && (
        <div className="px-5 py-2 border-b border-slate-800 bg-slate-800/30 flex items-center gap-4 text-xs text-slate-400 flex-wrap">
          <span>Mode: <span className="text-violet-300">{trace.policy.mode}</span></span>
          {trace.policy.compression_cap !== undefined && <span>Compress cap: <span className="text-amber-300">{(trace.policy.compression_cap*100).toFixed(0)}%</span></span>}
          {trace.task_type && <span>Task: <span className="text-white">{trace.task_type}</span></span>}
        </div>
      )}
      <div className="flex-1 overflow-y-auto p-3 space-y-0.5">
        {steps.length === 0
          ? <div className="flex items-center justify-center h-32 text-slate-500 text-sm">No trace steps available</div>
          : steps.map((s, i) => <TraceStep key={i} step={s} depth={0} />)
        }
      </div>
      <details className="border-t border-slate-700/50">
        <summary className="px-5 py-2 text-xs text-slate-500 hover:text-slate-300 cursor-pointer select-none">View raw JSON</summary>
        <pre className="px-5 py-3 text-xs text-slate-400 bg-slate-950/50 overflow-auto max-h-48 font-mono">{JSON.stringify(trace, null, 2)}</pre>
      </details>
    </div>
  );
}
