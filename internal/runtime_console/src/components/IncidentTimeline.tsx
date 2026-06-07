import React from 'react';

export const IncidentTimeline: React.FC = () => {
  return (
    <div className="bg-slate-900 rounded-lg p-6 border border-slate-700">
      <h3 className="text-xl font-bold mb-4 text-amber-400">Incident Timeline & Suppression</h3>
      <ul className="space-y-4">
        <li className="flex gap-4 items-center">
          <span className="text-slate-500 font-mono text-sm">10:45:00</span>
          <span className="px-2 py-1 bg-red-900/50 text-red-400 rounded text-xs border border-red-500/50">CRITICAL</span>
          <span className="text-slate-300">OpenAI API Outage Detected</span>
        </li>
        <li className="flex gap-4 items-center">
          <span className="text-slate-500 font-mono text-sm">10:45:05</span>
          <span className="px-2 py-1 bg-slate-800 text-slate-400 rounded text-xs border border-slate-600">SUPPRESSED</span>
          <span className="text-slate-500">Retry storm detected on Tenant_B (Subsumed by Root Outage)</span>
        </li>
      </ul>
    </div>
  );
};
