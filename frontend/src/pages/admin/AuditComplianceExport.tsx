import React, { useState } from 'react';

export const AuditComplianceExport: React.FC = () => {
  const [exporting, setExporting] = useState(false);

  const handleExport = () => {
    setExporting(true);
    setTimeout(() => setExporting(false), 2000);
  };

  return (
    <div className="bg-slate-900 border border-slate-700/60 rounded-xl p-6">
      <h2 className="text-xl font-bold text-white mb-2">Compliance & Audit Export</h2>
      <p className="text-slate-400 text-sm mb-6">Generate cryptographically verified logs for SOC2 / HIPAA compliance audits.</p>

      <div className="grid grid-cols-2 gap-6">
        <div className="space-y-4">
          <div>
            <label className="block text-sm font-medium text-slate-300 mb-1">Date Range</label>
            <select className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-white text-sm">
              <option>Last 30 Days</option>
              <option>Last 90 Days</option>
              <option>Year to Date</option>
            </select>
          </div>
          <div>
            <label className="block text-sm font-medium text-slate-300 mb-1">Log Type</label>
            <div className="space-y-2">
              {['Config Mutations', 'Budget Overrides', 'Routing Failovers', 'Auth Events'].map(l => (
                <label key={l} className="flex items-center gap-2 text-slate-400 text-sm">
                  <input type="checkbox" defaultChecked className="rounded bg-slate-800 border-slate-600" />
                  {l}
                </label>
              ))}
            </div>
          </div>
        </div>

        <div className="bg-slate-950 border border-slate-800 rounded-lg p-5 flex flex-col justify-center items-center text-center">
          <div className="w-12 h-12 rounded-full bg-purple-500/10 flex items-center justify-center mb-3">
            <span className="text-2xl">🛡️</span>
          </div>
          <h3 className="text-white font-semibold mb-1">Immutable Ledger</h3>
          <p className="text-slate-500 text-xs mb-6">Exports include SHA-256 chain hashes proving log integrity to auditors.</p>
          <button 
            onClick={handleExport}
            disabled={exporting}
            className="w-full py-2.5 bg-purple-600 hover:bg-purple-500 disabled:opacity-50 text-white font-semibold rounded-lg transition"
          >
            {exporting ? 'Generating CSV...' : 'Export Verified Logs'}
          </button>
        </div>
      </div>
    </div>
  );
};
