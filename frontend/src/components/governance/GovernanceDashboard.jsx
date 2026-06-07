import React, { useState, useMemo } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity, Shield, DollarSign, Database, Network, Inbox,
  RefreshCw, ChevronDown, Server
} from 'lucide-react';

import {
  fetchOverview, fetchMetrics, fetchCacheInsights,
  fetchRoutingStatus, fetchSafetyEvents, fetchDlqStatus, fetchCostUsage
} from '../../lib/governanceApi';
import { evaluateAlerts } from '../../lib/alertEngine';

import { AlertBanner } from './AlertBanner';
import { ControlPanel } from './ControlPanel';
import { CostTrendChart, QualityVsBudgetChart, CacheHitRateChart, TierDistributionChart, SystemHealthChart } from './MetricsCharts';
import { RoutingVisualization } from './RoutingVisualization';
import { SafetyEventsPanel } from './SafetyEventsPanel';
import { DlqMonitor } from './DlqMonitor';
import { RequestsTracePanel } from './RequestsTracePanel';

// ── Stat card ────────────────────────────────────────────────
function StatCard({ icon: Icon, label, value, sub, color = 'text-white', pulse = false }) {
  return (
    <div className="bg-slate-900 border border-slate-700/50 rounded-2xl p-4 space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-xs text-slate-500 font-medium">{label}</span>
        <Icon className={`w-4 h-4 ${color}`} />
      </div>
      <div className={`text-2xl font-bold ${color} ${pulse ? 'animate-pulse' : ''}`}>{value}</div>
      {sub && <p className="text-xs text-slate-500">{sub}</p>}
    </div>
  );
}

// ── Section wrapper ───────────────────────────────────────────
function Section({ title, icon: Icon, children, defaultOpen = true }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="space-y-3">
      <button
        className="flex items-center gap-2 text-sm font-semibold text-slate-300 hover:text-white transition-colors w-full text-left"
        onClick={() => setOpen(o => !o)}
      >
        <Icon className="w-4 h-4 text-slate-400" />
        {title}
        <ChevronDown className={`w-4 h-4 ml-auto text-slate-500 transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && children}
    </div>
  );
}

// ── Status chip ───────────────────────────────────────────────
function StatusChip({ status }) {
  const cfg = {
    healthy:  'bg-emerald-500/20 text-emerald-300 border-emerald-500/30',
    degraded: 'bg-red-500/20 text-red-300 border-red-500/30',
    warning:  'bg-amber-500/20 text-amber-300 border-amber-500/30',
    unknown:  'bg-slate-500/20 text-slate-400 border-slate-500/30',
  };
  const dot = {
    healthy: 'bg-emerald-400',
    degraded: 'bg-red-400 animate-pulse',
    warning:  'bg-amber-400 animate-pulse',
    unknown:  'bg-slate-500',
  };
  const s = status?.toLowerCase() || 'unknown';
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-xs font-medium ${cfg[s] || cfg.unknown}`}>
      <span className={`w-1.5 h-1.5 rounded-full ${dot[s] || dot.unknown}`} />
      {s}
    </span>
  );
}

// ── Main dashboard ────────────────────────────────────────────
export function GovernanceDashboard() {
  const qc = useQueryClient();
  const [dismissedAlerts, setDismissedAlerts] = useState(new Set());

  const REFETCH = 30_000;

  const { data: overview, isLoading: ovLoading } = useQuery({
    queryKey: ['gov-overview'],
    queryFn: fetchOverview,
    refetchInterval: REFETCH,
  });

  const { data: metrics } = useQuery({
    queryKey: ['gov-metrics'],
    queryFn: fetchMetrics,
    refetchInterval: REFETCH,
  });

  const { data: cache } = useQuery({
    queryKey: ['gov-cache'],
    queryFn: fetchCacheInsights,
    refetchInterval: 60_000,
  });

  const { data: routing } = useQuery({
    queryKey: ['gov-routing'],
    queryFn: fetchRoutingStatus,
    refetchInterval: REFETCH,
  });

  const { data: safetyData } = useQuery({
    queryKey: ['gov-safety'],
    queryFn: () => fetchSafetyEvents({ limit: 50 }),
    refetchInterval: 20_000,
  });

  const { data: dlq } = useQuery({
    queryKey: ['gov-dlq'],
    queryFn: fetchDlqStatus,
    refetchInterval: 15_000,
  });

  const { data: costData } = useQuery({
    queryKey: ['gov-cost'],
    queryFn: fetchCostUsage,
    refetchInterval: 60_000,
  });

  // Evaluate alerts from live data
  const allAlerts = useMemo(() => {
    const alerts = evaluateAlerts({
      overview: overview || {},
      dlq: dlq || {},
      safety: safetyData || {},
      routing: routing || {},
      cost: costData || {},
    });
    return alerts.filter(a => !dismissedAlerts.has(a.id));
  }, [overview, dlq, safetyData, routing, costData, dismissedAlerts]);

  const dismissAlert = (id) => setDismissedAlerts(prev => new Set([...prev, id]));
  const refresh = () => qc.invalidateQueries({ queryKey: ['gov-'] });

  // Derived KPIs
  const m = overview?.metrics || {};
  const policy = overview?.policy || {};
  const cacheHitRate = cache?.hit_rate ?? m.cache_hit_rate ?? 0;
  const dlqDepth = dlq?.total_depth ?? m.dlq_depth ?? 0;
  const safetyCount = m.safety_interventions_24h ?? 0;

  // Synthetic chart history (use real data if available; fallback to empty)
  const costHistory  = costData?.history || [];
  const qualityHist  = costData?.quality_history || [];
  const tierDist     = metrics?.tier_distribution || {};

  return (
    <div className="min-h-screen bg-[#070d1a] text-slate-100 p-4 md:p-6 space-y-6">

      {/* ── Header ─────────────────────────────────────────────── */}
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div className="space-y-1">
          <h1 className="text-xl font-bold text-white tracking-tight flex items-center gap-2">
            <Server className="w-5 h-5 text-violet-400" />
            AI Governance Dashboard
          </h1>
          <div className="flex items-center gap-3 text-xs text-slate-500 flex-wrap">
            <StatusChip status={overview?.status} />
            {overview?.trace_id && <span className="font-mono">{overview.trace_id.slice(0, 12)}…</span>}
            {overview?.generated_at && (
              <span>Updated {new Date(overview.generated_at * 1000).toLocaleTimeString()}</span>
            )}
            {overview?.degradation?.degraded && (
              <span className="text-red-400 font-medium flex items-center gap-1">
                ⚠ DEGRADED MODE
              </span>
            )}
          </div>
        </div>
        <button
          onClick={refresh}
          className="flex items-center gap-2 px-3 py-2 rounded-xl bg-slate-800 border border-slate-700
            text-xs text-slate-400 hover:text-white hover:bg-slate-700 transition-all"
        >
          <RefreshCw className="w-3.5 h-3.5" />
          Refresh
        </button>
      </div>

      {/* ── Alerts ─────────────────────────────────────────────── */}
      <AlertBanner alerts={allAlerts} onDismiss={dismissAlert} />

      {/* ── KPI row ────────────────────────────────────────────── */}
      <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-3">
        <StatCard
          icon={Database}
          label="Cache Hit Rate"
          value={`${(cacheHitRate * 100).toFixed(1)}%`}
          sub={`${cache?.total_hits ?? 0} hits`}
          color={cacheHitRate >= 0.5 ? 'text-emerald-400' : 'text-amber-400'}
        />
        <StatCard
          icon={Inbox}
          label="DLQ Depth"
          value={dlqDepth}
          sub="fast + slow queues"
          color={dlqDepth >= 100 ? 'text-red-400' : dlqDepth >= 20 ? 'text-amber-400' : 'text-white'}
          pulse={dlqDepth >= 100}
        />
        <StatCard
          icon={Shield}
          label="Safety Events 24h"
          value={safetyCount}
          sub="blocked inputs"
          color={safetyCount >= 50 ? 'text-red-400' : safetyCount >= 10 ? 'text-amber-400' : 'text-emerald-400'}
        />
        <StatCard
          icon={Activity}
          label="Policy Mode"
          value={policy.mode || '—'}
          sub={`Compress cap ${((policy.compression_cap ?? 0) * 100).toFixed(0)}%`}
          color="text-violet-300"
        />
        <StatCard
          icon={DollarSign}
          label="Budget Suppression"
          value={`${((m.budget_suppression_rate ?? 0) * 100).toFixed(1)}%`}
          sub="of requests blocked"
          color={(m.budget_suppression_rate ?? 0) > 0.25 ? 'text-red-400' : 'text-white'}
        />
        <StatCard
          icon={Network}
          label="Stability Changes"
          value={overview?.stability_limiter?.ROUTING_SHIFT?.last_1m ?? 0}
          sub="routing shifts / min"
          color="text-blue-300"
        />
      </div>

      {/* ── Metrics charts ─────────────────────────────────────── */}
      <Section title="Metrics & Visualizations" icon={Activity}>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
          <CacheHitRateChart
            hitRate={cacheHitRate}
            hits={cache?.total_hits ?? 0}
            misses={cache?.total_misses ?? 0}
          />
          <TierDistributionChart distribution={tierDist} />
          <div className="md:col-span-2">
            <CostTrendChart data={costHistory} />
          </div>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mt-4">
          <QualityVsBudgetChart data={qualityHist} />
          <div className="grid grid-cols-2 gap-3">
            <SystemHealthChart
              data={overview ? [{ value: cacheHitRate }] : []}
              metric="value" label="Cache Hit" color="#34d399"
            />
            <SystemHealthChart
              data={overview ? [{ value: metrics?.quality_avg ?? 0 }] : []}
              metric="value" label="Avg Quality" color="#60a5fa"
            />
            <SystemHealthChart
              data={overview ? [{ value: metrics?.compression_avg ?? 0 }] : []}
              metric="value" label="Avg Compression" color="#f59e0b"
            />
            <SystemHealthChart
              data={overview ? [{ value: m.budget_suppression_rate ?? 0 }] : []}
              metric="value" label="Suppression Rate" color="#f87171"
            />
          </div>
        </div>
      </Section>

      {/* ── Routing ────────────────────────────────────────────── */}
      <Section title="Routing Visualization" icon={Network}>
        <RoutingVisualization routingData={routing} />
      </Section>

      {/* ── Decision traces ────────────────────────────────────── */}
      <Section title="Request Decision Traces" icon={Activity}>
        <RequestsTracePanel />
      </Section>

      {/* ── Safety + DLQ ────────────────────────────────────────── */}
      <Section title="Safety & Reliability" icon={Shield}>
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
          <SafetyEventsPanel
            events={safetyData?.events || []}
            stats={safetyData?.stats || {}}
          />
          <DlqMonitor dlqData={dlq || {}} />
        </div>
      </Section>

      {/* ── Control panel ──────────────────────────────────────── */}
      <Section title="Control Panel" icon={Activity} defaultOpen={false}>
        <ControlPanel
          currentSettings={policy}
          onApplied={() => qc.invalidateQueries({ queryKey: ['gov-overview'] })}
        />
      </Section>

    </div>
  );
}
