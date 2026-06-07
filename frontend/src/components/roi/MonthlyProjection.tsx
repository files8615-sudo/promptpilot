import React from 'react';

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep'];
const SPEND =   [8200,  9100, 10400, 11200, 12800, 13200, 14100, 13800, 13580];
const SAVED =   [3100,  3800,  4600,  5100,  6200,  7100,  8300,  9200, 14820];

export const MonthlyProjection: React.FC = () => {
  const max = Math.max(...SPEND);

  return (
    <div className="bg-slate-900 border border-slate-700/60 rounded-2xl p-6">
      <div className="flex justify-between items-start mb-6">
        <div>
          <h3 className="text-lg font-bold text-white mb-1">Spend vs. Savings Trend</h3>
          <p className="text-slate-400 text-sm">Monthly trajectory — last 9 months</p>
        </div>
        <div className="flex gap-4 text-xs">
          <span className="flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-full bg-slate-500 inline-block" />Gross Spend</span>
          <span className="flex items-center gap-1.5 text-emerald-400"><span className="w-2.5 h-2.5 rounded-full bg-emerald-500 inline-block" />Cumulative Saved</span>
        </div>
      </div>
      <div className="flex items-end gap-2 h-40">
        {MONTHS.map((m, i) => (
          <div key={m} className="flex-1 flex flex-col items-center gap-1">
            <div className="w-full flex gap-0.5 items-end" style={{ height: '120px' }}>
              <div className="flex-1 bg-slate-700 rounded-t" style={{ height: `${(SPEND[i] / max) * 100}%` }} />
              <div className="flex-1 bg-emerald-500/70 rounded-t" style={{ height: `${(SAVED[i] / max) * 100}%` }} />
            </div>
            <span className="text-xs text-slate-500">{m}</span>
          </div>
        ))}
      </div>
      <div className="mt-4 p-3 bg-blue-900/20 border border-blue-500/30 rounded-xl">
        <p className="text-blue-400 text-sm font-bold">📈 Projected Q4 Savings: $52,000+</p>
        <p className="text-slate-400 text-xs mt-0.5">Based on current growth trajectory and cache efficiency improvements</p>
      </div>
    </div>
  );
};
