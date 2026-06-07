import React from 'react';
import { SystemHealthGrid } from '../../components/status/SystemHealthGrid';
import { IncidentCard } from '../../components/status/IncidentCard';

const INCIDENTS = [
  { id: 'INC-094', title: 'OpenAI API elevated latency', severity: 'degraded', started: '2h ago', resolved: true, duration: '14 min', affectedTenants: 0, note: 'Automatic failover to Anthropic activated. Zero requests dropped.' },
  { id: 'INC-093', title: 'Redis consumer group lag spike', severity: 'warning', started: '6h ago', resolved: true, duration: '3 min', affectedTenants: 0, note: 'XAUTOCLAIM triggered automatically. DLQ empty.' },
];

export const StatusPage: React.FC = () => (
  <div className="min-h-screen bg-slate-950 text-slate-200 p-8 font-sans">
    <div className="max-w-4xl mx-auto">
      {/* Header */}
      <div className="text-center mb-12">
        <div className="inline-flex items-center gap-2 px-4 py-1.5 rounded-full bg-emerald-500/10 border border-emerald-500/30 mb-6">
          <div className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
          <span className="text-emerald-400 text-sm font-semibold">All Systems Operational</span>
        </div>
        <h1 className="text-4xl font-bold text-white mb-3">Platform Status</h1>
        <p className="text-slate-400">Real-time operational transparency for all enterprise tenants.</p>
      </div>

      {/* System Health Grid */}
      <SystemHealthGrid />

      {/* Uptime Summary */}
      <div className="grid grid-cols-3 gap-4 mt-6 mb-10">
        {[
          { label: 'Routing Uptime (30d)', value: '99.98%', color: 'text-emerald-400' },
          { label: 'Avg Incident Duration', value: '8.5 min', color: 'text-blue-400' },
          { label: 'Zero Data Loss Events', value: '∞', color: 'text-purple-400' },
        ].map(s => (
          <div key={s.label} className="bg-slate-900 border border-slate-700/60 rounded-xl p-4 text-center">
            <p className={`text-2xl font-bold ${s.color}`}>{s.value}</p>
            <p className="text-slate-400 text-xs mt-1">{s.label}</p>
          </div>
        ))}
      </div>

      {/* Incident History */}
      <div>
        <h2 className="text-xl font-bold text-white mb-4">Recent Incidents</h2>
        <div className="space-y-3">
          {INCIDENTS.map(inc => <IncidentCard key={inc.id} incident={inc} />)}
        </div>
        <p className="text-center text-slate-600 text-sm mt-6">No incidents in the last 90 days beyond those listed above.</p>
      </div>
    </div>
  </div>
);
