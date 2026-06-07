import React, { useState } from 'react';
import { ShieldAlert, ShieldCheck, Filter } from 'lucide-react';

const RULE_COLOR = {
  PI: 'bg-red-500/20 text-red-300 border-red-500/30',
  JB: 'bg-orange-500/20 text-orange-300 border-orange-500/30',
  EX: 'bg-amber-500/20 text-amber-300 border-amber-500/30',
  EO: 'bg-fuchsia-500/20 text-fuchsia-300 border-fuchsia-500/30',
  SP: 'bg-blue-500/20 text-blue-300 border-blue-500/30',
  II: 'bg-yellow-500/20 text-yellow-300 border-yellow-500/30',
  RL: 'bg-rose-500/20 text-rose-300 border-rose-500/30',
};

const RULE_LABEL = {
  PI: 'Prompt Injection', JB: 'Jailbreak', EX: 'Exfiltration',
  EO: 'Encoding Obfuscation', SP: 'System Probe', II: 'Indirect Injection', RL: 'Recursive Loop',
};

function SafetyEventRow({ event, onClick }) {
  const prefix = (event.rule || '').split('-')[0] || 'PI';
  const ruleColor = RULE_COLOR[prefix] || 'bg-slate-500/20 text-slate-300 border-slate-500/30';
  const ts = event.ts || event.timestamp;
  const time = ts ? new Date(typeof ts === 'number' ? ts * 1000 : ts).toLocaleTimeString() : '—';

  return (
    <div
      className="flex items-start gap-3 px-4 py-3 rounded-xl bg-slate-800/40 hover:bg-slate-800/70
        border border-slate-700/30 cursor-pointer transition-all group"
      onClick={() => onClick?.(event)}
    >
      <ShieldAlert className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
      <div className="flex-1 min-w-0 space-y-1">
        <div className="flex items-center gap-2 flex-wrap">
          <span className={`text-xs px-2 py-0.5 rounded-md border font-mono ${ruleColor}`}>
            {event.rule || 'UNKNOWN'}
          </span>
          <span className="text-xs text-slate-300 font-medium">
            {RULE_LABEL[prefix] || prefix}
          </span>
          <span className="text-xs text-slate-500 ml-auto">{time}</span>
        </div>
        {event.endpoint && (
          <p className="text-xs text-slate-500 font-mono truncate">{event.endpoint}</p>
        )}
        {event.matched_text && (
          <p className="text-xs text-red-300/70 italic truncate">
            &ldquo;{event.matched_text.substring(0, 80)}&rdquo;
          </p>
        )}
        <div className="flex items-center gap-3 text-xs text-slate-600">
          {event.user_id && <span>user: {event.user_id}</span>}
          {event.trace_id && <span className="font-mono">{event.trace_id.substring(0, 8)}</span>}
        </div>
      </div>
    </div>
  );
}

export function SafetyEventsPanel({ events = [], stats = {} }) {
  const [filter, setFilter] = useState('all');
  const [selected, setSelected] = useState(null);

  const categories = ['all', ...Object.keys(RULE_LABEL)];
  const filtered = filter === 'all'
    ? events
    : events.filter(e => (e.rule || '').startsWith(filter));

  const totalBlocked = stats.total_blocked ?? events.length;
  const uniqueUsers = stats.unique_users ?? new Set(events.map(e => e.user_id).filter(Boolean)).size;

  return (
    <div className="bg-slate-900 border border-slate-700/50 rounded-2xl p-5 space-y-4">
      {/* Header */}
      <div className="flex items-start justify-between">
        <div>
          <h3 className="text-sm font-semibold text-white flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-red-400" />
            Safety Events
          </h3>
          <p className="text-xs text-slate-500 mt-0.5">Prompt injection & adversarial inputs</p>
        </div>
        <div className="flex gap-4 text-right">
          <div>
            <div className="text-lg font-bold text-red-400">{totalBlocked}</div>
            <div className="text-xs text-slate-500">blocked</div>
          </div>
          <div>
            <div className="text-lg font-bold text-amber-400">{uniqueUsers}</div>
            <div className="text-xs text-slate-500">users</div>
          </div>
        </div>
      </div>

      {/* Category filter */}
      <div className="flex items-center gap-1.5 flex-wrap">
        <Filter className="w-3.5 h-3.5 text-slate-500" />
        {categories.map(cat => (
          <button
            key={cat}
            onClick={() => setFilter(cat)}
            className={`text-xs px-2.5 py-1 rounded-lg border transition-all
              ${filter === cat
                ? 'bg-slate-700 border-slate-500 text-white'
                : 'border-slate-800 text-slate-500 hover:border-slate-700 hover:text-slate-300'
              }`}
          >
            {cat === 'all' ? 'All' : (RULE_LABEL[cat] || cat)}
          </button>
        ))}
      </div>

      {/* Events list */}
      <div className="space-y-2 max-h-80 overflow-y-auto pr-1">
        {filtered.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-24 gap-2">
            <ShieldCheck className="w-8 h-8 text-emerald-600" />
            <p className="text-sm text-slate-500">No safety events</p>
          </div>
        ) : (
          filtered.map((event, i) => (
            <SafetyEventRow key={i} event={event} onClick={setSelected} />
          ))
        )}
      </div>

      {/* Detail drawer */}
      {selected && (
        <div className="mt-2 bg-slate-800/60 border border-slate-700 rounded-xl p-4 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-300">Event Detail</span>
            <button onClick={() => setSelected(null)} className="text-slate-500 hover:text-white text-sm">✕</button>
          </div>
          <pre className="text-xs text-slate-400 font-mono overflow-auto max-h-40">
            {JSON.stringify(selected, null, 2)}
          </pre>
        </div>
      )}
    </div>
  );
}
