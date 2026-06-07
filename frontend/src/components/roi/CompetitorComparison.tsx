import React from 'react';

interface Props { totalSaved: number; }

const COMPETITORS = [
  { name: 'Direct OpenAI API', cost: 28400, color: 'bg-slate-600' },
  { name: 'Azure OpenAI', cost: 26100, color: 'bg-slate-700' },
  { name: 'Competitor Router', cost: 22000, color: 'bg-slate-700' },
  { name: 'Your Platform', cost: 28400 - 14820, color: 'bg-emerald-500' },
];

export const CompetitorComparison: React.FC<Props> = ({ totalSaved }) => {
  const max = Math.max(...COMPETITORS.map(c => c.cost));

  return (
    <div className="bg-slate-900 border border-slate-700/60 rounded-2xl p-6 h-full">
      <h3 className="text-lg font-bold text-white mb-1">Vs. Alternatives</h3>
      <p className="text-slate-400 text-sm mb-6">Monthly spend comparison</p>
      <div className="space-y-4">
        {COMPETITORS.map(c => (
          <div key={c.name}>
            <div className="flex justify-between text-sm mb-1.5">
              <span className={c.name === 'Your Platform' ? 'text-emerald-400 font-bold' : 'text-slate-400'}>{c.name}</span>
              <span className={c.name === 'Your Platform' ? 'text-emerald-400 font-bold' : 'text-slate-300'}>${c.cost.toLocaleString()}</span>
            </div>
            <div className="w-full h-2.5 bg-slate-800 rounded-full overflow-hidden">
              <div className={`h-full ${c.color} rounded-full`} style={{ width: `${(c.cost / max) * 100}%` }} />
            </div>
          </div>
        ))}
      </div>
      <div className="mt-6 p-3 bg-emerald-900/20 border border-emerald-500/30 rounded-xl">
        <p className="text-emerald-400 text-sm font-bold">You save ${totalSaved.toLocaleString()}/mo</p>
        <p className="text-slate-400 text-xs mt-0.5">vs. direct OpenAI API pricing</p>
      </div>
    </div>
  );
};
