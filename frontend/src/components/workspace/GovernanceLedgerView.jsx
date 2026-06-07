import React, { useState } from 'react';
import { ShieldCheck, Download, Lock, Search, FileText } from 'lucide-react';

export default function GovernanceLedgerView() {
  const [data] = useState([
    { id: 'ldg-8f92', timestamp: '2026-05-29 14:12:00', actor: 'system:drift-detector', action: 'anomaly_detected', target: 'anthropic-eu', hash: 'e3b0c44298fc1c149a...' },
    { id: 'ldg-8f91', timestamp: '2026-05-29 14:10:45', actor: 'user:jdoe', action: 'policy_update', target: 'routing_weights', hash: '8d969eef6ecad3c29a...' },
    { id: 'ldg-8f90', timestamp: '2026-05-29 13:45:10', actor: 'system:billing', action: 'tenant_isolated', target: 'org-zeta-dev', hash: '1b4f0e9851971998e7...' },
    { id: 'ldg-8f89', timestamp: '2026-05-29 13:00:00', actor: 'system:copilot', action: 'insight_generated', target: 'incident-402', hash: '4a44dc15364204a80f...' },
  ]);

  return (
    <div className="min-h-screen bg-app-dark text-white p-8 relative overflow-hidden">
      <div className="absolute inset-0 noise-overlay pointer-events-none" />
      <div className="absolute inset-0 grid-pattern pointer-events-none opacity-40" />

      <div className="max-w-7xl mx-auto relative z-10 animate-fade-in">
        <header className="mb-10 flex flex-col gap-2">
          <div className="flex justify-between items-end">
            <div>
              <h1 className="text-heading text-gradient">Immutable Governance Ledger</h1>
              <p className="text-secondary text-sm">Cryptographically secured audit trail of all control plane mutations.</p>
            </div>
            <button className="btn-primary btn-shimmer">
              <Download className="w-4 h-4" />
              Export SOC2 / HIPAA Report
            </button>
          </div>
        </header>

        <div className="card-glass p-6 animate-slide-up" style={{ animationDelay: '100ms' }}>
          
          {/* Controls */}
          <div className="flex gap-4 mb-6">
            <div className="relative flex-1">
              <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-secondary" />
              <input 
                type="text" 
                placeholder="Search ledger by actor, target, or hash..." 
                className="input-base input-dark pl-10"
              />
            </div>
            <button className="btn-secondary btn-secondary-dark px-4">
              <FileText className="w-4 h-4" /> Filter by Date
            </button>
          </div>

          {/* Ledger Table */}
          <div className="overflow-x-auto rounded-lg border border-border-faint">
            <table className="w-full text-left border-collapse">
              <thead className="bg-bg-subtle">
                <tr className="border-b border-border-strong text-xs text-secondary uppercase tracking-wider">
                  <th className="p-4">Ledger ID</th>
                  <th className="p-4">Timestamp (UTC)</th>
                  <th className="p-4">Actor</th>
                  <th className="p-4">Action</th>
                  <th className="p-4">Target Entity</th>
                  <th className="p-4">Cryptographic Hash</th>
                </tr>
              </thead>
              <tbody className="bg-bg-raised">
                {data.map((row, i) => (
                  <tr key={i} className="border-b border-border-faint hover:bg-bg-subtle transition-colors">
                    <td className="p-4 font-mono text-xs text-indigo-400">{row.id}</td>
                    <td className="p-4 text-xs font-mono text-secondary">{row.timestamp}</td>
                    <td className="p-4 text-sm">
                      <span className={`badge ${row.actor.startsWith('system') ? 'badge-slate' : 'badge-brand'}`}>
                        {row.actor}
                      </span>
                    </td>
                    <td className="p-4 text-sm font-medium text-white">{row.action}</td>
                    <td className="p-4 text-sm text-secondary">{row.target}</td>
                    <td className="p-4">
                      <div className="flex items-center gap-2">
                        <Lock className="w-3 h-3 text-emerald-500" />
                        <span className="font-mono text-xs text-emerald-400/80">{row.hash}</span>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="mt-4 flex items-center justify-between text-xs text-secondary">
            <div className="flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-emerald-500" />
              <span>Chain Integrity: Verified</span>
            </div>
            <span>Showing 4 of 1,024,892 records</span>
          </div>
        </div>

      </div>
    </div>
  );
}
