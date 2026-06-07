import React, { useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  BarChart,
  Bar,
} from 'recharts';
import { API_BASE_URL } from '../config';
import { useAuth } from '../contexts/AuthContext';

const TABS = {
  overview: 'Workflow ROI',
  traces: 'Request Traces',
  trends: 'Trend View',
};

function formatCurrency(value) {
  const num = Number(value || 0);
  return `$${num.toFixed(4)}`;
}

function formatPct(value) {
  const num = Number(value || 0);
  return `${num.toFixed(1)}%`;
}

function formatTrafficType(value) {
  return String(value || "real").replace("_", " ");
}

function formatDate(ts) {
  if (!ts) return '-';
  return new Date(ts).toLocaleString();
}

function confidenceTone(confidence) {
  if (confidence === 'high') return 'bg-emerald-100 text-emerald-700';
  if (confidence === 'medium') return 'bg-amber-100 text-amber-700';
  return 'bg-rose-100 text-rose-700';
}

function deployTone(recommendation) {
  if (recommendation === 'enable') return 'bg-emerald-100 text-emerald-700';
  if (recommendation === 'cautious_enable') return 'bg-amber-100 text-amber-700';
  return 'bg-rose-100 text-rose-700';
}

function formatDeployRecommendation(value) {
  return String(value || 'do_not_enable').replace(/_/g, ' ');
}

const ObservabilityDashboard = () => {
  const { getAuthHeaders, isAuthenticated } = useAuth();
  const [activeTab, setActiveTab] = useState('overview');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const [stats, setStats] = useState(null);
  const [roiSummary, setRoiSummary] = useState(null);
  const [recentTraces, setRecentTraces] = useState([]);
  const [selectedTraceId, setSelectedTraceId] = useState('');
  const [selectedTrace, setSelectedTrace] = useState(null);
  const [workflowProfiles, setWorkflowProfiles] = useState([]);
  const [selectedWorkflow, setSelectedWorkflow] = useState('');
  const [workflowReport, setWorkflowReport] = useState(null);

  const fetchWorkflowReport = async (workflowId) => {
    if (!workflowId || !isAuthenticated) return;

    try {
      const headers = getAuthHeaders();
      const res = await axios.get(`${API_BASE_URL}/api/observability/workflow-roi-report`, {
        headers,
        params: { workflow_profile: workflowId, limit: 100 },
      });
      setWorkflowReport(res.data || null);
    } catch (err) {
      console.error('Workflow ROI report load error:', err);
    }
  };

  const fetchDashboardData = async () => {
    if (!isAuthenticated) {
      setLoading(false);
      return;
    }

    setLoading(true);
    setError('');
    try {
      const headers = getAuthHeaders();
      const [statsRes, roiRes, tracesRes, profilesRes, workflowRes] = await Promise.all([
        axios.get(`${API_BASE_URL}/api/observability/user-stats`, { headers }),
        axios.get(`${API_BASE_URL}/api/observability/roi-summary`, { headers }),
        axios.get(`${API_BASE_URL}/api/observability/recent-traces?limit=25`, { headers }),
        axios.get(`${API_BASE_URL}/api/observability/workflow-profiles`, { headers }),
        axios.get(`${API_BASE_URL}/api/observability/workflow-roi-report?limit=100`, { headers }),
      ]);

      setStats(statsRes.data || null);
      setRoiSummary(roiRes.data || null);
      const traces = tracesRes.data?.traces || [];
      setRecentTraces(traces);
      if (traces.length && !selectedTraceId) {
        setSelectedTraceId(traces[0].trace_id);
      }

      const profiles = profilesRes.data?.profiles || [];
      setWorkflowProfiles(profiles);
      const defaultWorkflow =
        workflowRes.data?.workflow_profile?.id ||
        roiRes.data?.top_workflow_profile ||
        profiles[0]?.id ||
        'general';
      setWorkflowReport(workflowRes.data || null);
      setSelectedWorkflow((current) => current || defaultWorkflow);
    } catch (err) {
      setError('Unable to load workflow ROI metrics right now.');
      console.error('Observability dashboard load error:', err);
    } finally {
      setLoading(false);
    }
  };

  const fetchTrace = async (traceId) => {
    if (!traceId || !isAuthenticated) return;

    try {
      const headers = getAuthHeaders();
      const res = await axios.get(`${API_BASE_URL}/api/observability/trace/${traceId}`, { headers });
      setSelectedTrace(res.data || null);
    } catch (err) {
      setSelectedTrace(null);
      console.error('Trace fetch error:', err);
    }
  };

  useEffect(() => {
    fetchDashboardData();
  }, [isAuthenticated]);

  useEffect(() => {
    if (selectedWorkflow) {
      fetchWorkflowReport(selectedWorkflow);
    }
  }, [selectedWorkflow, isAuthenticated]);

  useEffect(() => {
    if (selectedTraceId) {
      fetchTrace(selectedTraceId);
    }
  }, [selectedTraceId]);

  const trendData = useMemo(() => {
    return [...recentTraces]
      .slice(0, 14)
      .reverse()
      .map((trace, idx) => ({
        index: idx + 1,
        cost_usd: Number(trace.cost_usd || 0),
        cost_saved_usd: Number(trace.cost_saved_usd || 0),
        quality_delta: Number(trace.quality_delta || 0),
        tokens_saved: Number(trace.tokens_saved || 0),
      }));
  }, [recentTraces]);

  const modelDistributionData = useMemo(() => {
    const map = stats?.model_distribution || {};
    return Object.entries(map).map(([name, value]) => ({ name, value: Number(value || 0) }));
  }, [stats]);

  const workflowBreakdownData = useMemo(() => {
    const map = stats?.workflow_breakdown || {};
    return Object.entries(map).map(([workflowId, value]) => ({
      workflowId,
      label: value?.workflow_profile?.name || workflowId,
      net_savings_usd: Number(value?.net_savings_usd || 0),
      avg_quality_delta: Number(value?.avg_quality_delta || 0),
      audited_requests: Number(value?.audited_requests || 0),
    }));
  }, [stats]);

  const deploymentSafety = stats?.deployment_safety || {};
  const auditedRequests = Number(deploymentSafety?.audited_requests || 0);
  const fallbackRatePct = auditedRequests > 0
    ? (Number(deploymentSafety?.fallback_count || 0) / auditedRequests) * 100
    : 0;
  const qualityRegressionRatePct = auditedRequests > 0
    ? (Number(deploymentSafety?.quality_regression_count || 0) / auditedRequests) * 100
    : 0;
  const selectedTrustAssurance = selectedTrace?.trust_assurance || {};
  const selectedConfidence = selectedTrustAssurance?.confidence || {};
  const selectedRegression = selectedTrustAssurance?.regression || {};
  const selectedDeployment = selectedTrustAssurance?.deployment || {};
  const selectedReport = selectedTrustAssurance?.report || {};

  if (!isAuthenticated) {
    return (
      <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-amber-900">
        Sign in to view workflow ROI, request traces, and monetization proof.
      </div>
    );
  }

  if (loading) {
    return (
      <div className="flex h-48 items-center justify-center">
        <div className="h-8 w-8 animate-spin rounded-full border-b-2 border-indigo-600" />
      </div>
    );
  }

  return (
    <div className="mt-8 space-y-6">
      <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
          <div>
            <h3 className="text-xl font-semibold text-slate-900">Workflow ROI Command Center</h3>
            <p className="text-sm text-slate-600">
              Buyer-facing proof for cost, quality, trust, and pilot readiness.
            </p>
          </div>
          {roiSummary?.message && (
            <p className="text-sm text-emerald-700 md:max-w-xl">{roiSummary.message}</p>
          )}
        </div>
      </div>

      {error && <div className="rounded-xl border border-red-200 bg-red-50 p-3 text-red-800">{error}</div>}

      <div className="grid grid-cols-1 gap-4 md:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <p className="text-xs uppercase tracking-wide text-slate-500">Audited Requests</p>
          <p className="mt-2 text-2xl font-semibold text-slate-900">{workflowReport?.totals?.audited_requests || 0}</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <p className="text-xs uppercase tracking-wide text-slate-500">Net Savings</p>
          <p className="mt-2 text-2xl font-semibold text-emerald-700">{formatCurrency(workflowReport?.totals?.net_savings_usd)}</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <p className="text-xs uppercase tracking-wide text-slate-500">Avg Quality Delta</p>
          <p className="mt-2 text-2xl font-semibold text-slate-900">
            {Number(workflowReport?.totals?.avg_quality_delta || 0) >= 0 ? '+' : ''}
            {Number(workflowReport?.totals?.avg_quality_delta || 0).toFixed(1)}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <p className="text-xs uppercase tracking-wide text-slate-500">Quality Regressions</p>
          <p className="mt-2 text-2xl font-semibold text-slate-900">{formatPct(qualityRegressionRatePct)}</p>
        </div>
      </div>

      <div className="rounded-2xl border border-slate-200 bg-white shadow-sm">
        <div className="flex flex-wrap gap-2 border-b border-slate-200 p-3">
          {Object.entries(TABS).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setActiveTab(key)}
              className={`rounded-lg px-3 py-1.5 text-sm font-medium transition ${
                activeTab === key
                  ? 'bg-slate-900 text-white'
                  : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {activeTab === 'overview' && (
          <div className="space-y-4 p-4">
            <div className="grid gap-4 lg:grid-cols-[1.4fr,0.8fr]">
              <div className="rounded-2xl border border-slate-200 p-5">
                <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
                  <div>
                    <p className="text-xs uppercase tracking-[0.2em] text-slate-500">Workflow</p>
                    <h4 className="mt-1 text-lg font-semibold text-slate-900">
                      {workflowReport?.workflow_profile?.name || 'General Workflow'}
                    </h4>
                    <p className="mt-1 text-sm text-slate-600">
                      {workflowReport?.workflow_profile?.headline || 'Select a workflow to inspect commercialization proof.'}
                    </p>
                  </div>
                  <select
                    value={selectedWorkflow}
                    onChange={(event) => setSelectedWorkflow(event.target.value)}
                    className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700 outline-none focus:border-indigo-500"
                  >
                    {workflowProfiles.map((profile) => (
                      <option key={profile.id} value={profile.id}>
                        {profile.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="mt-5 grid gap-4 md:grid-cols-4">
                  <div className="rounded-2xl bg-slate-50 p-4">
                    <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Baseline Cost</p>
                    <p className="mt-2 text-xl font-semibold text-slate-900">{formatCurrency(workflowReport?.totals?.baseline_cost_usd)}</p>
                  </div>
                  <div className="rounded-2xl bg-slate-50 p-4">
                    <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Optimized Cost</p>
                    <p className="mt-2 text-xl font-semibold text-slate-900">{formatCurrency(workflowReport?.totals?.optimized_cost_usd)}</p>
                  </div>
                  <div className="rounded-2xl bg-slate-50 p-4">
                    <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Fallback Rate</p>
                    <p className="mt-2 text-xl font-semibold text-slate-900">{formatPct(workflowReport?.totals?.fallback_rate_pct)}</p>
                  </div>
                  <div className="rounded-2xl bg-slate-50 p-4">
                    <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Avg Overhead</p>
                    <p className="mt-2 text-xl font-semibold text-slate-900">{Number(workflowReport?.totals?.avg_control_plane_overhead_ms || 0).toFixed(0)} ms</p>
                  </div>
                </div>

                <div className="mt-5 rounded-2xl border border-cyan-200 bg-cyan-50 p-4">
                  <p className="text-xs uppercase tracking-[0.18em] text-cyan-700">Pilot Readiness</p>
                  <p className="mt-2 text-base font-semibold text-slate-900">
                    {workflowReport?.pilot_readiness?.status === 'pilot_ready'
                      ? 'Paid pilot ready'
                      : workflowReport?.pilot_readiness?.status === 'collect_more_proof'
                        ? 'Close, but still proving'
                        : 'Need more audited evidence'}
                  </p>
                  <p className="mt-1 text-sm text-slate-700">{workflowReport?.pilot_readiness?.message}</p>
                </div>
              </div>

              <div className="rounded-2xl border border-slate-200 p-5">
                <p className="text-sm font-semibold text-slate-800">Deployment Safety</p>
                <div className="mt-4 space-y-3 text-sm text-slate-700">
                  <div className="flex items-center justify-between">
                    <span>Audited requests</span>
                    <span className="font-semibold text-slate-900">{auditedRequests}</span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span>Fallback rate</span>
                    <span className="font-semibold text-slate-900">{formatPct(fallbackRatePct)}</span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span>Quality regression rate</span>
                    <span className="font-semibold text-slate-900">{formatPct(qualityRegressionRatePct)}</span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span>Pass-through ready</span>
                    <span className="font-semibold text-slate-900">{deploymentSafety?.pass_through_ready ? 'Yes' : 'No'}</span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span>Rollback ready</span>
                    <span className="font-semibold text-slate-900">{deploymentSafety?.rollback_ready ? 'Yes' : 'No'}</span>
                  </div>
                </div>
                <div className="mt-5 rounded-2xl border border-slate-200 bg-slate-50 p-4">
                  <p className="text-xs uppercase tracking-[0.18em] text-slate-500">Trust Posture</p>
                  <div className="mt-3 space-y-2 text-sm text-slate-700">
                    <div className="flex items-center justify-between gap-3">
                      <span>Dominant confidence</span>
                      <span className={`rounded-full px-2 py-1 text-xs font-semibold ${confidenceTone(workflowReport?.trust_summary?.dominant_confidence)}`}>
                        {workflowReport?.trust_summary?.dominant_confidence || 'low'}
                      </span>
                    </div>
                    <div className="flex items-center justify-between gap-3">
                      <span>Stable run rate</span>
                      <span className="font-semibold text-slate-900">{formatPct(workflowReport?.trust_summary?.stable_run_rate_pct)}</span>
                    </div>
                    <div className="flex items-center justify-between gap-3">
                      <span>Real traffic rate</span>
                      <span className="font-semibold text-slate-900">{formatPct(workflowReport?.trust_summary?.real_traffic_rate_pct)}</span>
                    </div>
                    <div className="flex items-center justify-between gap-3">
                      <span>Deployment recommendation</span>
                      <span className={`rounded-full px-2 py-1 text-xs font-semibold ${deployTone(workflowReport?.deployment_summary?.dominant_recommendation)}`}>
                        {formatDeployRecommendation(workflowReport?.deployment_summary?.dominant_recommendation)}
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            </div>

            <div className="grid gap-4 lg:grid-cols-2">
              <div className="rounded-2xl border border-slate-200 p-4">
                <p className="text-sm font-semibold text-slate-800">Workflow Savings Table</p>
                <div className="mt-4 overflow-x-auto">
                  <table className="min-w-full divide-y divide-slate-200">
                    <thead className="bg-slate-50">
                      <tr>
                        <th className="px-4 py-2 text-left text-xs font-medium uppercase tracking-wider text-slate-500">Workflow</th>
                        <th className="px-4 py-2 text-left text-xs font-medium uppercase tracking-wider text-slate-500">Savings</th>
                        <th className="px-4 py-2 text-left text-xs font-medium uppercase tracking-wider text-slate-500">Quality</th>
                        <th className="px-4 py-2 text-left text-xs font-medium uppercase tracking-wider text-slate-500">Audits</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200 bg-white">
                      {workflowBreakdownData.length === 0 && (
                        <tr>
                          <td colSpan={4} className="px-4 py-4 text-sm text-slate-500">
                            No workflow audits yet. Run a shadow comparison to create the first proof set.
                          </td>
                        </tr>
                      )}
                      {workflowBreakdownData.map((row) => (
                        <tr key={row.workflowId}>
                          <td className="px-4 py-3 text-sm text-slate-900">{row.label}</td>
                          <td className="px-4 py-3 text-sm text-emerald-700">{formatCurrency(row.net_savings_usd)}</td>
                          <td className="px-4 py-3 text-sm text-slate-700">
                            {row.avg_quality_delta >= 0 ? '+' : ''}
                            {row.avg_quality_delta.toFixed(1)}
                          </td>
                          <td className="px-4 py-3 text-sm text-slate-700">{row.audited_requests}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="rounded-2xl border border-slate-200 p-4">
                <p className="text-sm font-semibold text-slate-800">Model Distribution</p>
                <div className="mt-4 h-72">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={modelDistributionData}>
                      <CartesianGrid strokeDasharray="3 3" />
                      <XAxis dataKey="name" />
                      <YAxis />
                      <Tooltip />
                      <Legend />
                      <Bar dataKey="value" fill="#2563eb" name="Requests" />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>
            </div>
          </div>
        )}

        {activeTab === 'traces' && (
          <div className="grid grid-cols-1 gap-4 p-4 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-200">
              <div className="border-b border-slate-200 px-4 py-2 text-sm font-semibold text-slate-800">Recent Audited Traces</div>
              <div className="max-h-[420px] overflow-y-auto">
                {recentTraces.length === 0 && (
                  <p className="p-4 text-sm text-slate-500">No traces yet. Run a shadow comparison to generate a proof trail.</p>
                )}
                {recentTraces.map((trace) => (
                  <button
                    key={trace.trace_id}
                    type="button"
                    onClick={() => setSelectedTraceId(trace.trace_id)}
                    className={`w-full border-b border-slate-100 px-4 py-3 text-left hover:bg-slate-50 ${
                      selectedTraceId === trace.trace_id ? 'bg-slate-50' : ''
                    }`}
                  >
                    <div className="flex items-center justify-between gap-3">
                      <p className="text-sm font-medium text-slate-900">{trace.trace_id}</p>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded-full bg-slate-100 px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-slate-600">
                          {trace.workflow_profile || 'general'}
                        </span>
                        <span className={`rounded-full px-2 py-1 text-[10px] font-semibold uppercase tracking-wider ${confidenceTone(trace.confidence)}`}>
                          {trace.confidence || 'low'}
                        </span>
                        <span className={`rounded-full px-2 py-1 text-[10px] font-semibold uppercase tracking-wider ${deployTone(trace.deploy_recommendation)}`}>
                          {formatDeployRecommendation(trace.deploy_recommendation)}
                        </span>
                      </div>
                    </div>
                    <p className="mt-1 text-xs text-slate-500">{formatDate(trace.created_at)}</p>
                    <p className="mt-1 text-xs text-slate-700">
                      Cost {formatCurrency(trace.cost_usd)} | Saved {formatCurrency(trace.cost_saved_usd)} | Quality {trace.quality_delta >= 0 ? '+' : ''}{trace.quality_delta}
                    </p>
                    <p className="mt-1 text-xs text-slate-500">Traffic: {formatTrafficType(trace.traffic_type)}</p>
                    {trace.aha_moment && <p className="mt-2 text-xs text-slate-500">{trace.aha_moment}</p>}
                  </button>
                ))}
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 p-4">
              <p className="text-sm font-semibold text-slate-800">Trace Timeline</p>
              {!selectedTrace && <p className="mt-3 text-sm text-slate-500">Select a trace to inspect events.</p>}
              {selectedTrace?.roi_audit?.aha_moment && (
                <div className="mt-3 rounded-xl bg-cyan-50 p-3 text-sm text-cyan-900">
                  {selectedTrace.roi_audit.aha_moment}
                </div>
              )}
              {selectedTrustAssurance?.report && (
                <div className="mt-3 rounded-xl border border-slate-200 bg-slate-50 p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`rounded-full px-2 py-1 text-[10px] font-semibold uppercase tracking-wider ${confidenceTone(selectedConfidence?.confidence)}`}>
                      {selectedConfidence?.confidence || 'low'} confidence
                    </span>
                    <span className={`rounded-full px-2 py-1 text-[10px] font-semibold uppercase tracking-wider ${deployTone(selectedDeployment?.deploy_recommendation)}`}>
                      {formatDeployRecommendation(selectedDeployment?.deploy_recommendation)}
                    </span>
                    <span className="rounded-full bg-slate-200 px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-slate-700">
                      {selectedConfidence?.based_on || 'synthetic'}
                    </span>
                  </div>
                  <p className="mt-3 text-sm text-slate-800">{selectedReport.summary}</p>
                  <p className="mt-2 text-sm text-slate-600">{selectedReport.recommendation}</p>
                  <div className="mt-3 space-y-1 text-xs text-slate-600">
                    <p>Quality impact: {selectedReport.quality_impact}</p>
                    <p>Latency impact: {selectedReport.latency_impact}</p>
                    <p>Sample size: {selectedConfidence?.sample_size ?? 0} | Stability: {selectedConfidence?.stability || 'unknown'}</p>
                  </div>
                </div>
              )}
              {selectedRegression?.regression_detected && (
                <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
                  <p className="font-semibold">Regression detected</p>
                  <p className="mt-1">{selectedRegression?.alert}</p>
                  <p className="mt-2 text-xs uppercase tracking-[0.18em] text-amber-700">
                    Recommended action: {selectedRegression?.recommended_action}
                  </p>
                </div>
              )}
              {selectedTrace?.events?.length > 0 && (
                <div className="mt-3 max-h-[320px] space-y-3 overflow-y-auto pr-1">
                  {selectedTrace.events.map((event, idx) => (
                    <div key={`${event.phase}-${idx}`} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                      <div className="flex items-center justify-between">
                        <p className="text-sm font-semibold text-slate-900">{event.phase}</p>
                        <span className="text-xs text-slate-500">{event.duration_ms} ms</span>
                      </div>
                      <p className="mt-1 text-sm text-slate-700">{event.decision}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}

        {activeTab === 'trends' && (
          <div className="grid grid-cols-1 gap-4 p-4 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-200 p-4">
              <p className="text-sm font-semibold text-slate-800">Cost and Savings Trend</p>
              <div className="mt-4 h-72">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={trendData}>
                    <CartesianGrid strokeDasharray="3 3" />
                    <XAxis dataKey="index" />
                    <YAxis />
                    <Tooltip />
                    <Legend />
                    <Line type="monotone" dataKey="cost_usd" stroke="#0f766e" strokeWidth={2} name="Optimized Cost" />
                    <Line type="monotone" dataKey="cost_saved_usd" stroke="#2563eb" strokeWidth={2} name="Savings" />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 p-4">
              <p className="text-sm font-semibold text-slate-800">Quality and Token Trend</p>
              <div className="mt-4 h-72">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={trendData}>
                    <CartesianGrid strokeDasharray="3 3" />
                    <XAxis dataKey="index" />
                    <YAxis />
                    <Tooltip />
                    <Legend />
                    <Line type="monotone" dataKey="quality_delta" stroke="#f59e0b" strokeWidth={2} name="Quality Delta" />
                    <Line type="monotone" dataKey="tokens_saved" stroke="#7c3aed" strokeWidth={2} name="Tokens Saved" />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

export default ObservabilityDashboard;
