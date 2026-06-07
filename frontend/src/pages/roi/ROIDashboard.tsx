import React from 'react';
import { SavingsBreakdown } from '../../components/roi/SavingsBreakdown';
import { CompetitorComparison } from '../../components/roi/CompetitorComparison';
import { MonthlyProjection } from '../../components/roi/MonthlyProjection';

export const ROIDashboard: React.FC = () => {
  const stats = {
    totalSaved: 14820,
    routedRequests: 1_247_000,
    cacheHitRate: 34.2,
    avgLatency: 620,
    premiumAvoided: 8340,
    carbonSaved: 12.4,
  };

  return (
    <div className="min-h-screen bg-slate-950 text-slate-200 p-8 font-sans">
      <div className="max-w-7xl mx-auto">
        {/* Header */}
        <div className="mb-10">
          <p className="text-slate-500 text-sm font-medium uppercase tracking-widest mb-2">ROI Analytics</p>
          <h1 className="text-4xl font-bold text-white tracking-tight">Your Platform Returns</h1>
          <p className="text-slate-400 mt-2 text-lg">Real savings vs. direct API usage. Last 30 days.</p>
        </div>

        {/* Hero Metrics Row */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-8">
          {[
            { label: 'Total Saved', value: `$${stats.totalSaved.toLocaleString()}`, sub: 'vs direct OpenAI pricing', color: 'from-emerald-500/20', border: 'border-emerald-500/30', text: 'text-emerald-400' },
            { label: 'Requests Routed', value: `${(stats.routedRequests / 1000).toFixed(0)}K`, sub: 'this month', color: 'from-blue-500/20', border: 'border-blue-500/30', text: 'text-blue-400' },
            { label: 'Cache Hit Rate', value: `${stats.cacheHitRate}%`, sub: 'semantic cache efficiency', color: 'from-purple-500/20', border: 'border-purple-500/30', text: 'text-purple-400' },
            { label: 'Avg Latency', value: `${stats.avgLatency}ms`, sub: 'P50 across all providers', color: 'from-amber-500/20', border: 'border-amber-500/30', text: 'text-amber-400' },
          ].map(m => (
            <div key={m.label} className={`bg-gradient-to-br ${m.color} to-transparent border ${m.border} rounded-2xl p-5`}>
              <p className={`text-3xl font-bold ${m.text} mb-1`}>{m.value}</p>
              <p className="text-slate-300 text-sm font-medium">{m.label}</p>
              <p className="text-slate-500 text-xs mt-1">{m.sub}</p>
            </div>
          ))}
        </div>

        {/* Detail Panels */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <div className="lg:col-span-2"><SavingsBreakdown /></div>
          <div><CompetitorComparison totalSaved={stats.totalSaved} /></div>
          <div className="lg:col-span-3"><MonthlyProjection /></div>
        </div>
      </div>
    </div>
  );
};
