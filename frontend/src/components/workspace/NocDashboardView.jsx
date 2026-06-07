import React, { useState, useEffect } from 'react';
import { Server, ShieldAlert, Zap, GitCommit, GitMerge, AlertTriangle } from 'lucide-react';
import { motion } from 'framer-motion';
import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer } from 'recharts';

export default function NocDashboardView() {
  // Mock NOC Data for UI purposes
  const [data] = useState({
    providers: [
      { id: 'openai-east', status: 'healthy', latency: 45, error_rate: 0.001 },
      { id: 'anthropic-eu', status: 'degraded', latency: 320, error_rate: 0.05 },
      { id: 'gemini-global', status: 'healthy', latency: 85, error_rate: 0.000 },
    ],
    isolations: [
      { tenant_id: 'org-acme-prod', reason: 'budget_exceeded', active_since: '2h ago' },
      { tenant_id: 'org-zeta-dev', reason: 'retry_storm', active_since: '5m ago' }
    ],
    drift_anomalies: [
      { id: 'anm-1', type: 'latency_spike', severity: 'high', detected_at: '10m ago', description: 'Anthropic EU P95 > 300ms' },
      { id: 'anm-2', type: 'margin_drop', severity: 'medium', detected_at: '1h ago', description: 'Avg margin dropped below 30%' }
    ]
  });

  // Mock latency data for the chart
  const latencyData = [
    { time: '10:00', openai: 40, anthropic: 65, gemini: 80 },
    { time: '10:05', openai: 42, anthropic: 70, gemini: 82 },
    { time: '10:10', openai: 45, anthropic: 68, gemini: 85 },
    { time: '10:15', openai: 41, anthropic: 120, gemini: 81 },
    { time: '10:20', openai: 44, anthropic: 250, gemini: 84 },
    { time: '10:25', openai: 46, anthropic: 310, gemini: 86 },
    { time: '10:30', openai: 45, anthropic: 320, gemini: 85 },
  ];

  const container = {
    hidden: { opacity: 0 },
    show: {
      opacity: 1,
      transition: { staggerChildren: 0.1 }
    }
  };

  const item = {
    hidden: { opacity: 0, x: -20 },
    show: { opacity: 1, x: 0, transition: { type: "spring", stiffness: 300, damping: 24 } }
  };

  return (
    <div className="min-h-screen bg-app-dark text-white p-8 relative overflow-hidden">
      {/* Background Decor */}
      <div className="absolute inset-0 noise-overlay pointer-events-none" />
      <div className="absolute inset-0 grid-pattern pointer-events-none opacity-40" />

      <motion.div 
        initial="hidden"
        animate="show"
        variants={container}
        className="max-w-7xl mx-auto relative z-10"
      >
        <motion.header variants={item} className="mb-10 flex flex-col gap-2">
          <h1 className="text-heading text-gradient">NOC Operations Cockpit</h1>
          <p className="text-secondary text-sm">Real-time observability, isolation controls, and drift detection.</p>
        </motion.header>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
          
          {/* Main Content Area */}
          <div className="col-span-1 lg:col-span-2 flex flex-col gap-6">
            
            {/* Chart Section */}
            <motion.div variants={item} className="card-glass p-6">
              <div className="flex items-center gap-2 mb-6">
                <Server className="w-5 h-5 text-indigo-400" />
                <h2 className="text-lg font-bold">Fleet Latency (P95)</h2>
              </div>
              <div className="h-[250px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={latencyData} margin={{ top: 5, right: 20, left: 0, bottom: 5 }}>
                    <XAxis dataKey="time" stroke="#64748b" tick={{fill: '#94a3b8', fontSize: 12}} tickLine={false} axisLine={false} />
                    <YAxis stroke="#64748b" tick={{fill: '#94a3b8', fontSize: 12}} tickLine={false} axisLine={false} width={40} />
                    <Tooltip 
                      contentStyle={{ backgroundColor: 'rgba(15, 23, 42, 0.9)', border: '1px solid rgba(99, 102, 241, 0.2)', borderRadius: '8px' }}
                      itemStyle={{ color: '#e2e8f0' }}
                    />
                    <Line type="monotone" dataKey="openai" stroke="#6366f1" strokeWidth={2} dot={false} activeDot={{ r: 6 }} />
                    <Line type="monotone" dataKey="anthropic" stroke="#f59e0b" strokeWidth={2} dot={false} activeDot={{ r: 6 }} />
                    <Line type="monotone" dataKey="gemini" stroke="#10b981" strokeWidth={2} dot={false} activeDot={{ r: 6 }} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </motion.div>

            {/* Provider Health Grid */}
            <motion.div variants={item} className="card-glass p-6">
              <div className="flex items-center gap-2 mb-6">
                <ShieldAlert className="w-5 h-5 text-indigo-400" />
                <h2 className="text-lg font-bold">Provider Fleet Status</h2>
              </div>
              <div className="flex flex-col gap-3">
                {data.providers.map(p => (
                  <div key={p.id} className="flex items-center justify-between p-4 bg-bg-subtle rounded-xl border border-border-faint hover:border-border-subtle transition-colors">
                    <div className="flex items-center gap-4">
                      <div className="status-dot">
                        <div className={`w-3 h-3 rounded-full ${p.status === 'healthy' ? 'bg-emerald-500' : 'bg-amber-500'}`} />
                      </div>
                      <div>
                        <div className="font-semibold text-sm">{p.id}</div>
                        <div className="text-xs text-secondary capitalize">{p.status}</div>
                      </div>
                    </div>
                    <div className="flex gap-6 text-sm">
                      <div className="flex flex-col items-end">
                        <span className="text-secondary text-xs">Latency (P95)</span>
                        <span className={`font-mono ${p.latency > 200 ? 'text-amber-400' : 'text-white'}`}>{p.latency}ms</span>
                      </div>
                      <div className="flex flex-col items-end">
                        <span className="text-secondary text-xs">Error Rate</span>
                        <span className={`font-mono ${p.error_rate > 0.01 ? 'text-amber-400' : 'text-white'}`}>{(p.error_rate * 100).toFixed(2)}%</span>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </motion.div>

            {/* Timeline Viewer */}
            <motion.div variants={item} className="card-glass p-6">
              <div className="flex items-center gap-2 mb-6">
                <GitMerge className="w-5 h-5 text-emerald-400" />
                <h2 className="text-lg font-bold">Causal Debugging Timeline (Sample)</h2>
              </div>
              <div className="relative pl-6 border-l border-border-strong ml-4 flex flex-col gap-6">
                
                <div className="relative group">
                  <div className="absolute -left-[31px] bg-bg-raised border border-border-strong w-4 h-4 rounded-full flex items-center justify-center transition-colors group-hover:border-emerald-500/50">
                    <div className="w-2 h-2 rounded-full bg-emerald-500 shadow-[0_0_8px_rgba(16,185,129,0.5)]" />
                  </div>
                  <div className="text-xs text-emerald-400 font-bold mb-1 transition-colors">Request Received</div>
                  <div className="text-sm bg-bg-subtle p-3 rounded-lg border border-border-faint transition-colors group-hover:border-emerald-500/30">
                    Tenant <code>org-acme</code> payload received. (12:00:01)
                  </div>
                </div>

                <div className="relative group">
                  <div className="absolute -left-[31px] bg-bg-raised border border-border-strong w-4 h-4 rounded-full flex items-center justify-center transition-colors group-hover:border-indigo-500/50">
                    <div className="w-2 h-2 rounded-full bg-indigo-500 shadow-[0_0_8px_rgba(99,102,241,0.5)]" />
                  </div>
                  <div className="text-xs text-indigo-400 font-bold mb-1 transition-colors">Policy Engine: Evaluated</div>
                  <div className="text-sm bg-bg-subtle p-3 rounded-lg border border-border-faint transition-colors group-hover:border-indigo-500/30">
                    Routed to <code>openai-east</code>. Fallback: <code>anthropic-eu</code>. (12:00:01)
                  </div>
                </div>

                <div className="relative group">
                  <div className="absolute -left-[31px] bg-bg-raised border border-border-strong w-4 h-4 rounded-full flex items-center justify-center transition-colors group-hover:border-amber-500/50">
                    <div className="w-2 h-2 rounded-full bg-amber-500 shadow-[0_0_8px_rgba(245,158,11,0.8)] animate-pulse" />
                  </div>
                  <div className="text-xs text-amber-400 font-bold mb-1 transition-colors">Anomaly Detected</div>
                  <div className="text-sm bg-amber-500/5 p-3 rounded-lg border border-amber-500/20 text-amber-100 transition-colors group-hover:border-amber-500/40">
                    Latency exceeded threshold. Escalating to fallback. (12:00:02)
                  </div>
                </div>

              </div>
            </motion.div>
          </div>

          {/* Sidebar Area */}
          <div className="col-span-1 flex flex-col gap-6">
            
            {/* Active Isolations */}
            <motion.div variants={item} className="card-glass p-6">
              <div className="flex items-center gap-2 mb-4">
                <ShieldAlert className="w-5 h-5 text-red-400 animate-pulse" />
                <h2 className="text-lg font-bold">Active Isolations</h2>
              </div>
              <div className="flex flex-col gap-3">
                {data.isolations.map((iso, i) => (
                  <div key={i} className="p-3 bg-red-500/10 border border-red-500/20 rounded-lg shadow-[0_0_15px_rgba(239,68,68,0.1)] hover:shadow-[0_0_20px_rgba(239,68,68,0.2)] transition-shadow">
                    <div className="font-mono text-sm text-red-400 font-bold">{iso.tenant_id}</div>
                    <div className="flex justify-between mt-2">
                      <span className="text-xs text-red-300 opacity-80">{iso.reason}</span>
                      <span className="text-xs text-red-400">{iso.active_since}</span>
                    </div>
                  </div>
                ))}
              </div>
            </motion.div>

            {/* Drift Anomalies */}
            <motion.div variants={item} className="card-glass p-6">
              <div className="flex items-center gap-2 mb-4">
                <Zap className="w-5 h-5 text-amber-400" />
                <h2 className="text-lg font-bold">Drift Anomalies</h2>
              </div>
              <div className="flex flex-col gap-3">
                {data.drift_anomalies.map((anm) => (
                  <div key={anm.id} className="p-3 bg-bg-subtle border border-border-faint rounded-lg hover:border-amber-500/50 transition-colors group">
                    <div className="flex items-center gap-2 mb-1">
                      <AlertTriangle className={`w-3 h-3 ${anm.severity === 'high' ? 'text-red-400' : 'text-amber-400'}`} />
                      <span className="text-xs font-bold text-white capitalize group-hover:text-indigo-200 transition-colors">{anm.type.replace('_', ' ')}</span>
                    </div>
                    <p className="text-xs text-secondary leading-relaxed group-hover:text-slate-300 transition-colors">{anm.description}</p>
                    <div className="mt-2 text-[10px] text-secondary opacity-60 uppercase">{anm.detected_at}</div>
                  </div>
                ))}
              </div>
            </motion.div>

          </div>

        </div>
      </motion.div>
    </div>
  );
}
