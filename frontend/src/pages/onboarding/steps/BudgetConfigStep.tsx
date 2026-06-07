import React, { useState } from 'react';

interface Props { onNext: () => void; onBack: () => void; onUpdate: (d: any) => void; }

export const BudgetConfigStep: React.FC<Props> = ({ onNext, onBack, onUpdate }) => {
  const [monthly, setMonthly] = useState('1000');
  const [throttleAt, setThrottleAt] = useState(80);
  const [alertEmails, setAlertEmails] = useState('');

  const handleNext = () => {
    onUpdate({ monthlyCap: monthly, throttleAt, alertEmails });
    onNext();
  };

  return (
    <div>
      <h2 className="text-2xl font-bold text-white mb-1">Configure Budget Guardrails</h2>
      <p className="text-slate-400 mb-8">Prevent runaway costs before they happen. You can adjust these anytime.</p>

      <div className="space-y-6">
        <div>
          <label className="block text-sm font-medium text-slate-300 mb-2">Monthly Budget Cap (USD)</label>
          <div className="relative">
            <span className="absolute left-4 top-1/2 -translate-y-1/2 text-slate-400 font-medium">$</span>
            <input
              type="number"
              value={monthly}
              onChange={e => setMonthly(e.target.value)}
              className="w-full pl-8 pr-4 py-3 bg-slate-800 border border-slate-700 rounded-xl text-white focus:outline-none focus:ring-2 focus:ring-blue-500 transition"
            />
          </div>
        </div>

        <div>
          <div className="flex justify-between mb-2">
            <label className="text-sm font-medium text-slate-300">Throttle at Usage</label>
            <span className={`text-sm font-bold ${throttleAt >= 90 ? 'text-red-400' : throttleAt >= 75 ? 'text-amber-400' : 'text-emerald-400'}`}>{throttleAt}%</span>
          </div>
          <input
            type="range" min="50" max="95" step="5"
            value={throttleAt}
            onChange={e => setThrottleAt(Number(e.target.value))}
            className="w-full accent-blue-500"
          />
          <div className="flex justify-between text-xs text-slate-500 mt-1">
            <span>Aggressive savings</span>
            <span>Higher availability</span>
          </div>
        </div>

        <div>
          <label className="block text-sm font-medium text-slate-300 mb-2">Alert Emails (comma separated)</label>
          <input
            value={alertEmails}
            onChange={e => setAlertEmails(e.target.value)}
            placeholder="cto@acme.com, finance@acme.com"
            className="w-full px-4 py-3 bg-slate-800 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 transition"
          />
        </div>

        {/* Preview card */}
        <div className="bg-slate-800/60 border border-slate-700/50 rounded-xl p-4">
          <p className="text-xs text-slate-400 mb-2 uppercase tracking-wider font-medium">Budget Preview</p>
          <div className="flex justify-between text-sm">
            <span className="text-slate-300">Hard stop at</span>
            <span className="text-white font-bold">${(Number(monthly)).toLocaleString()}</span>
          </div>
          <div className="flex justify-between text-sm mt-1">
            <span className="text-slate-300">Throttle warning at</span>
            <span className="text-amber-400 font-bold">${(Number(monthly) * throttleAt / 100).toLocaleString(undefined, {maximumFractionDigits: 0})}</span>
          </div>
        </div>
      </div>

      <div className="flex gap-3 mt-8">
        <button onClick={onBack} className="flex-1 py-3.5 bg-slate-800 hover:bg-slate-700 text-slate-300 font-semibold rounded-xl transition">← Back</button>
        <button onClick={handleNext} className="flex-[2] py-3.5 bg-blue-600 hover:bg-blue-500 text-white font-semibold rounded-xl transition hover:shadow-lg hover:shadow-blue-500/20">Continue →</button>
      </div>
    </div>
  );
};
