import React from 'react';

const BREAKDOWN = [
  { category: 'Semantic Cache Hits', saved: 6240, pct: 42, color: 'bg-emerald-500' },
  { category: 'Smart Model Downgrade', saved: 4120, pct: 28, color: 'bg-blue-500' },
  { category: 'Failover vs Retry Cost', saved: 2680, pct: 18, color: 'bg-purple-500' },
  { category: 'Batch Optimization', saved: 1780, pct: 12, color: 'bg-amber-500' },
];

export const SavingsBreakdown: React.FC = () => (
  <div className="bg-slate-900 border border-slate-700/60 rounded-2xl p-6">
    <h3 className="text-lg font-bold text-white mb-1">Savings Breakdown</h3>
    <p className="text-slate-400 text-sm mb-6">Where your savings come from</p>
    <div className="space-y-4">
      {BREAKDOWN.map(b => (
        <div key={b.category}>
          <div className="flex justify-between items-center mb-1.5">
            <span className="text-slate-300 text-sm">{b.category}</span>
            <span className="text-white font-bold text-sm">${b.saved.toLocaleString()}</span>
          </div>
          <div className="w-full h-2 bg-slate-800 rounded-full overflow-hidden">
            <div className={`h-full ${b.color} rounded-full transition-all duration-700`} style={{ width: `${b.pct}%` }} />
          </div>
          <p className="text-xs text-slate-500 mt-1">{b.pct}% of total savings</p>
        </div>
      ))}
    </div>
  </div>
);
