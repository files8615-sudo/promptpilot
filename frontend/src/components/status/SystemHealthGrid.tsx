import React from 'react';

const SYSTEMS = [
  { name: 'Routing Engine', status: 'operational', latency: '12ms' },
  { name: 'Provider: OpenAI', status: 'operational', latency: '820ms' },
  { name: 'Provider: Anthropic', status: 'operational', latency: '940ms' },
  { name: 'Provider: Gemini', status: 'operational', latency: '680ms' },
  { name: 'Billing Gate', status: 'operational', latency: '<1ms' },
  { name: 'Redis Streams', status: 'operational', latency: '0.4ms' },
  { name: 'Telemetry Warehouse', status: 'operational', latency: 'async' },
  { name: 'WebSocket Layer', status: 'operational', latency: 'realtime' },
];

const STATUS_STYLES: Record<string, { dot: string; badge: string; label: string }> = {
  operational: { dot: 'bg-emerald-400', badge: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30', label: 'Operational' },
  degraded:    { dot: 'bg-amber-400',   badge: 'bg-amber-500/10 text-amber-400 border-amber-500/30',       label: 'Degraded' },
  outage:      { dot: 'bg-red-400',     badge: 'bg-red-500/10 text-red-400 border-red-500/30',             label: 'Outage' },
};

export const SystemHealthGrid: React.FC = () => (
  <div className="bg-slate-900 border border-slate-700/60 rounded-2xl overflow-hidden">
    <div className="px-5 py-4 border-b border-slate-700/60">
      <h3 className="text-sm font-semibold text-slate-300 uppercase tracking-wider">System Components</h3>
    </div>
    <div className="divide-y divide-slate-800/60">
      {SYSTEMS.map(s => {
        const style = STATUS_STYLES[s.status];
        return (
          <div key={s.name} className="flex items-center justify-between px-5 py-3.5">
            <div className="flex items-center gap-3">
              <div className={`w-2 h-2 rounded-full ${style.dot}`} />
              <span className="text-slate-200 text-sm font-medium">{s.name}</span>
            </div>
            <div className="flex items-center gap-4">
              <span className="text-slate-500 text-xs">{s.latency}</span>
              <span className={`px-2 py-0.5 rounded-full text-xs font-medium border ${style.badge}`}>{style.label}</span>
            </div>
          </div>
        );
      })}
    </div>
  </div>
);
