import React, { useState } from 'react';
import {
  LineChart, Line, AreaChart, Area, PieChart, Pie, Cell,
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Legend
} from 'recharts';

const TIER_COLORS = { cheap: '#34d399', mid: '#60a5fa', high: '#f472b6', unknown: '#94a3b8' };

const TOOLTIP_STYLE = {
  backgroundColor: '#0f172a',
  border: '1px solid #334155',
  borderRadius: 8,
  fontSize: 12,
  color: '#cbd5e1',
};

// ── Cost Trend Chart ──────────────────────────────────────────
export function CostTrendChart({ data = [] }) {
  return (
    <div className="bg-slate-900 border border-slate-700/50 rounded-2xl p-5 space-y-3">
      <div>
        <h3 className="text-sm font-semibold text-white">Cost Trend</h3>
        <p className="text-xs text-slate-500">USD spend over time</p>
      </div>
      <ResponsiveContainer width="100%" height={180}>
        <AreaChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
          <defs>
            <linearGradient id="costGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#f59e0b" stopOpacity={0.3} />
              <stop offset="95%" stopColor="#f59e0b" stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
          <XAxis dataKey="ts" tick={{ fontSize: 10, fill: '#64748b' }} />
          <YAxis tick={{ fontSize: 10, fill: '#64748b' }} tickFormatter={v => `$${v.toFixed(3)}`} />
          <Tooltip contentStyle={TOOLTIP_STYLE} formatter={v => [`$${v.toFixed(4)}`, 'Cost']} />
          <Area type="monotone" dataKey="cost_usd" stroke="#f59e0b" fill="url(#costGrad)" strokeWidth={2} dot={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

// ── Quality vs Budget Chart ───────────────────────────────────
export function QualityVsBudgetChart({ data = [] }) {
  return (
    <div className="bg-slate-900 border border-slate-700/50 rounded-2xl p-5 space-y-3">
      <div>
        <h3 className="text-sm font-semibold text-white">Quality vs Budget</h3>
        <p className="text-xs text-slate-500">Quality score and suppression rate over time</p>
      </div>
      <ResponsiveContainer width="100%" height={180}>
        <LineChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
          <XAxis dataKey="ts" tick={{ fontSize: 10, fill: '#64748b' }} />
          <YAxis yAxisId="left" tick={{ fontSize: 10, fill: '#64748b' }} domain={[0, 1]} />
          <YAxis yAxisId="right" orientation="right" tick={{ fontSize: 10, fill: '#64748b' }} domain={[0, 1]} />
          <Tooltip contentStyle={TOOLTIP_STYLE} />
          <Legend wrapperStyle={{ fontSize: 11, color: '#94a3b8' }} />
          <Line yAxisId="left" type="monotone" dataKey="quality" stroke="#34d399" strokeWidth={2} dot={false} name="Quality" />
          <Line yAxisId="right" type="monotone" dataKey="suppression" stroke="#f87171" strokeWidth={2} dot={false} name="Suppression" strokeDasharray="4 2" />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

// ── Cache Hit Rate Gauge ──────────────────────────────────────
export function CacheHitRateChart({ hitRate = 0, hits = 0, misses = 0 }) {
  const pct = Math.round(hitRate * 100);
  const data = [
    { name: 'Hits',   value: hits },
    { name: 'Misses', value: misses },
  ];
  const COLORS = ['#34d399', '#475569'];

  return (
    <div className="bg-slate-900 border border-slate-700/50 rounded-2xl p-5 flex flex-col items-center gap-2">
      <div className="text-sm font-semibold text-white">Cache Hit Rate</div>
      <div className="relative">
        <ResponsiveContainer width={140} height={140}>
          <PieChart>
            <Pie data={data} cx="50%" cy="50%" innerRadius={45} outerRadius={60} dataKey="value" strokeWidth={0}>
              {data.map((_, i) => <Cell key={i} fill={COLORS[i]} />)}
            </Pie>
          </PieChart>
        </ResponsiveContainer>
        <div className="absolute inset-0 flex flex-col items-center justify-center">
          <span className="text-2xl font-bold text-white">{pct}%</span>
          <span className="text-xs text-slate-500">hit rate</span>
        </div>
      </div>
      <div className="flex gap-4 text-xs text-slate-400">
        <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-emerald-400 inline-block" />Hits: {hits}</span>
        <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-slate-500 inline-block" />Misses: {misses}</span>
      </div>
    </div>
  );
}

// ── Tier Distribution Chart ───────────────────────────────────
export function TierDistributionChart({ distribution = {} }) {
  const data = Object.entries(distribution).map(([k, v]) => ({ name: k, value: v }));
  return (
    <div className="bg-slate-900 border border-slate-700/50 rounded-2xl p-5 space-y-3">
      <div>
        <h3 className="text-sm font-semibold text-white">Model Tier Distribution</h3>
        <p className="text-xs text-slate-500">Routing across cost tiers</p>
      </div>
      <ResponsiveContainer width="100%" height={160}>
        <BarChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" vertical={false} />
          <XAxis dataKey="name" tick={{ fontSize: 11, fill: '#94a3b8' }} />
          <YAxis tick={{ fontSize: 10, fill: '#64748b' }} />
          <Tooltip contentStyle={TOOLTIP_STYLE} />
          <Bar dataKey="value" radius={[4, 4, 0, 0]}>
            {data.map((d, i) => <Cell key={i} fill={TIER_COLORS[d.name] || '#94a3b8'} />)}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

// ── System Health Sparkline ───────────────────────────────────
export function SystemHealthChart({ data = [], metric = 'value', label = 'Metric', color = '#60a5fa' }) {
  return (
    <div className="bg-slate-900 border border-slate-700/50 rounded-2xl p-4 space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-xs font-medium text-slate-400">{label}</span>
        <span className="text-base font-bold text-white">
          {data.length ? data[data.length - 1][metric]?.toFixed?.(2) ?? data[data.length - 1][metric] : '—'}
        </span>
      </div>
      <ResponsiveContainer width="100%" height={50}>
        <AreaChart data={data} margin={{ top: 2, right: 0, bottom: 0, left: 0 }}>
          <defs>
            <linearGradient id={`grad-${label}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor={color} stopOpacity={0.3} />
              <stop offset="95%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          <Area type="monotone" dataKey={metric} stroke={color} fill={`url(#grad-${label})`} strokeWidth={1.5} dot={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}
