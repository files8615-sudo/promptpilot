import React, { useState } from 'react';

export const RoutingPolicyEditor: React.FC = () => {
  const [rules, setRules] = useState([
    { id: 1, condition: 'tenant.risk_score > 80', action: 'FORCE_ROUTE', provider: 'gpt-4o-mini' },
    { id: 2, condition: 'request.tokens > 32000', action: 'FORCE_ROUTE', provider: 'gemini-1.5-pro' },
  ]);

  return (
    <div className="bg-slate-900 border border-slate-700/60 rounded-xl p-6">
      <div className="flex justify-between items-center mb-6">
        <div>
          <h2 className="text-xl font-bold text-white">Global Routing Policies</h2>
          <p className="text-slate-400 text-sm">Create deterministic overrides that bypass EQS.</p>
        </div>
        <button className="px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white text-sm font-semibold rounded-lg transition">
          + Add Rule
        </button>
      </div>

      <div className="space-y-3">
        {rules.map((rule, idx) => (
          <div key={rule.id} className="flex items-center gap-4 bg-slate-950 border border-slate-800 rounded-lg p-4">
            <div className="flex items-center justify-center w-6 h-6 rounded-full bg-slate-800 text-slate-400 text-xs font-bold">
              {idx + 1}
            </div>
            <div className="flex-1 flex items-center gap-3">
              <span className="text-slate-400 text-sm">IF</span>
              <input value={rule.condition} className="bg-slate-800 text-emerald-400 font-mono text-sm px-3 py-1.5 rounded w-1/3 border border-slate-700" readOnly />
              <span className="text-slate-400 text-sm">THEN</span>
              <span className="bg-amber-500/10 text-amber-400 border border-amber-500/30 text-xs font-bold px-2 py-1 rounded">
                {rule.action}
              </span>
              <span className="bg-slate-800 text-white text-sm px-3 py-1.5 rounded border border-slate-700">
                {rule.provider}
              </span>
            </div>
            <button className="text-slate-500 hover:text-red-400 transition">Delete</button>
          </div>
        ))}
      </div>
      <div className="mt-6 flex justify-end">
        <button className="px-5 py-2.5 bg-emerald-600 hover:bg-emerald-500 text-white font-semibold rounded-lg transition">
          Deploy Policies
        </button>
      </div>
    </div>
  );
};
