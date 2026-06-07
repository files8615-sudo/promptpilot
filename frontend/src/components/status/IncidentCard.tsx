import React, { useState } from 'react';

interface Incident {
  id: string; title: string; severity: string;
  started: string; resolved: boolean; duration: string;
  affectedTenants: number; note: string;
}

const SEVERITY_STYLES: Record<string, string> = {
  degraded: 'border-amber-500/30 bg-amber-500/5',
  warning:  'border-blue-500/30 bg-blue-500/5',
  outage:   'border-red-500/30 bg-red-500/5',
};

const SEVERITY_BADGE: Record<string, string> = {
  degraded: 'bg-amber-500/10 text-amber-400 border-amber-500/30',
  warning:  'bg-blue-500/10 text-blue-400 border-blue-500/30',
  outage:   'bg-red-500/10 text-red-400 border-red-500/30',
};

export const IncidentCard: React.FC<{ incident: Incident }> = ({ incident: inc }) => {
  const [expanded, setExpanded] = useState(false);

  return (
    <div className={`border rounded-xl overflow-hidden ${SEVERITY_STYLES[inc.severity]}`}>
      <button className="w-full text-left px-5 py-4 flex items-center justify-between" onClick={() => setExpanded(e => !e)}>
        <div className="flex items-center gap-3">
          <span className={`px-2 py-0.5 rounded-full text-xs font-medium border ${SEVERITY_BADGE[inc.severity]}`}>
            {inc.severity.toUpperCase()}
          </span>
          <span className="text-white font-medium text-sm">{inc.title}</span>
          {inc.resolved && <span className="px-2 py-0.5 rounded-full text-xs bg-emerald-500/10 text-emerald-400 border border-emerald-500/30">Resolved</span>}
        </div>
        <div className="flex items-center gap-4 text-slate-500 text-xs">
          <span>{inc.started}</span>
          <span className={`transition-transform ${expanded ? 'rotate-180' : ''}`}>▼</span>
        </div>
      </button>
      {expanded && (
        <div className="px-5 pb-4 space-y-2 border-t border-slate-700/40">
          <div className="flex gap-6 pt-3 text-sm">
            <div><p className="text-slate-500 text-xs">Duration</p><p className="text-white font-medium">{inc.duration}</p></div>
            <div><p className="text-slate-500 text-xs">Tenants Affected</p><p className="text-white font-medium">{inc.affectedTenants === 0 ? 'None' : inc.affectedTenants}</p></div>
            <div><p className="text-slate-500 text-xs">ID</p><p className="text-slate-300 font-mono text-xs">{inc.id}</p></div>
          </div>
          <p className="text-slate-300 text-sm bg-slate-900/60 rounded-lg p-3">{inc.note}</p>
        </div>
      )}
    </div>
  );
};
