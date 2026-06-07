import React, { useState } from 'react';
import { TrendingUp, DollarSign, TrendingDown, Activity, BarChart3, LineChart as LineChartIcon } from 'lucide-react';
import { motion } from 'framer-motion';
import { ComposedChart, Line, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer } from 'recharts';

export default function EconomicsDashboardView() {
  const [data] = useState({
    futures: [
      { provider: 'openai-gpt4', current_cost_per_1k: 0.03, projected_cost_30d: 0.028, trend: 'down' },
      { provider: 'anthropic-opus', current_cost_per_1k: 0.015, projected_cost_30d: 0.016, trend: 'up' }
    ],
    margins: {
      average_margin_pct: 42.5,
      cache_savings_usd: 12500,
      monthly_revenue_usd: 150000,
      cogs_usd: 86250
    }
  });

  const costData = [
    { day: '01', actual: 4200, projected: 4100 },
    { day: '05', actual: 4400, projected: 4300 },
    { day: '10', actual: 4100, projected: 4200 },
    { day: '15', actual: 4800, projected: 4600 },
    { day: '20', actual: 4600, projected: 4800 },
    { day: '25', actual: null, projected: 5100 },
    { day: '30', actual: null, projected: 5300 },
  ];

  const container = {
    hidden: { opacity: 0 },
    show: {
      opacity: 1,
      transition: { staggerChildren: 0.1 }
    }
  };

  const item = {
    hidden: { opacity: 0, y: 20 },
    show: { opacity: 1, y: 0, transition: { type: "spring", stiffness: 300, damping: 24 } }
  };

  return (
    <div className="min-h-screen bg-app-dark text-white p-8 relative overflow-hidden">
      <div className="absolute inset-0 noise-overlay pointer-events-none" />
      <div className="absolute inset-0 grid-pattern pointer-events-none opacity-40" />

      <motion.div 
        initial="hidden"
        animate="show"
        variants={container}
        className="max-w-7xl mx-auto relative z-10"
      >
        <motion.header variants={item} className="mb-10 flex flex-col gap-2">
          <h1 className="text-heading text-gradient-green">Economic Intelligence & Cost Futures</h1>
          <p className="text-secondary text-sm">Predictive modeling for provider cost trajectories and real-time margin analysis.</p>
        </motion.header>

        {/* Top Level KPIs */}
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6 mb-10">
          <motion.div variants={item} className="card-glass p-6">
            <div className="flex justify-between items-start mb-4">
              <span className="text-sm font-medium text-secondary">Average Margin</span>
              <Activity className="w-5 h-5 text-emerald-400" />
            </div>
            <div className="text-3xl font-bold text-num text-white mb-1">{data.margins.average_margin_pct}%</div>
            <span className="text-xs text-emerald-400 flex items-center gap-1"><TrendingUp className="w-3 h-3"/> +2.4% vs last week</span>
          </motion.div>

          <motion.div variants={item} className="card-glass p-6">
            <div className="flex justify-between items-start mb-4">
              <span className="text-sm font-medium text-secondary">Cache Savings</span>
              <DollarSign className="w-5 h-5 text-indigo-400" />
            </div>
            <div className="text-3xl font-bold text-num text-white mb-1">${data.margins.cache_savings_usd.toLocaleString()}</div>
            <span className="text-xs text-indigo-400 font-medium">Semantic Cache ROI</span>
          </motion.div>
          
          <motion.div variants={item} className="card-glass p-6">
            <div className="flex justify-between items-start mb-4">
              <span className="text-sm font-medium text-secondary">Est. Monthly Revenue</span>
              <BarChart3 className="w-5 h-5 text-blue-400" />
            </div>
            <div className="text-3xl font-bold text-num text-white mb-1">${data.margins.monthly_revenue_usd.toLocaleString()}</div>
            <span className="text-xs text-secondary font-medium">Based on current run rate</span>
          </motion.div>

          <motion.div variants={item} className="card-glass p-6">
            <div className="flex justify-between items-start mb-4">
              <span className="text-sm font-medium text-secondary">COGS (Compute)</span>
              <DollarSign className="w-5 h-5 text-amber-400" />
            </div>
            <div className="text-3xl font-bold text-num text-white mb-1">${data.margins.cogs_usd.toLocaleString()}</div>
            <span className="text-xs text-secondary font-medium">Total token consumption cost</span>
          </motion.div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 mb-10">
          {/* Chart */}
          <motion.div variants={item} className="col-span-1 lg:col-span-2 card-glass p-6">
            <div className="flex items-center gap-2 mb-6">
              <LineChartIcon className="w-5 h-5 text-emerald-400" />
              <h2 className="text-lg font-bold">Actual vs Projected Spend (30d)</h2>
            </div>
            <div className="h-[280px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={costData} margin={{ top: 5, right: 0, left: -20, bottom: 5 }}>
                  <XAxis dataKey="day" stroke="#64748b" tick={{fill: '#94a3b8', fontSize: 12}} tickLine={false} axisLine={false} />
                  <YAxis stroke="#64748b" tick={{fill: '#94a3b8', fontSize: 12}} tickLine={false} axisLine={false} />
                  <Tooltip 
                    contentStyle={{ backgroundColor: 'rgba(15, 23, 42, 0.9)', border: '1px solid rgba(16, 185, 129, 0.2)', borderRadius: '8px' }}
                    itemStyle={{ color: '#e2e8f0' }}
                  />
                  <Bar dataKey="actual" fill="#10b981" radius={[4, 4, 0, 0]} maxBarSize={40} />
                  <Line type="monotone" dataKey="projected" stroke="#6366f1" strokeWidth={3} strokeDasharray="5 5" dot={false} />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          </motion.div>

          {/* Cost Futures Engine Table */}
          <motion.div variants={item} className="col-span-1 card-glass p-6">
            <h2 className="text-lg font-bold mb-6">Provider Outlook</h2>
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-border-strong text-xs text-secondary uppercase tracking-wider">
                    <th className="pb-3 pl-2">Model</th>
                    <th className="pb-3">Projected</th>
                    <th className="pb-3">Trend</th>
                  </tr>
                </thead>
                <tbody>
                  {data.futures.map((f, i) => (
                    <tr key={i} className="border-b border-border-faint hover:bg-bg-subtle transition-colors group">
                      <td className="py-4 pl-2 font-mono text-sm group-hover:text-indigo-300 transition-colors">{f.provider}</td>
                      <td className="py-4 text-sm font-bold text-white">${f.projected_cost_30d}</td>
                      <td className="py-4">
                        {f.trend === 'down' ? (
                          <span className="badge badge-green"><TrendingDown className="w-3 h-3 mr-1" /> Decr</span>
                        ) : (
                          <span className="badge badge-amber"><TrendingUp className="w-3 h-3 mr-1" /> Incr</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </motion.div>
        </div>

      </motion.div>
    </div>
  );
}
