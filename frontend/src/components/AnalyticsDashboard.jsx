import React, { useState, useEffect, useRef } from 'react';
import { useAuth } from '../contexts/AuthContext';
import axios from 'axios';
import { API_BASE_URL, WS_BASE_URL } from '../config';
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  PieChart,
  Pie,
  Cell,
  LineChart,
  Line,
  ResponsiveContainer
} from 'recharts';
import { TrendingUp, Users, MessageSquare, Star, Activity, Shield, Download, FileJson, Zap, DollarSign, Cpu } from 'lucide-react';
import ObservabilityDashboard from './ObservabilityDashboard';
import RouterSavingsDashboard from './RouterSavingsDashboard';

const AnalyticsDashboard = () => {
  const { getAuthHeaders, isAuthenticated, session } = useAuth();
  const [analytics, setAnalytics] = useState(null);
  const [auditLogs, setAuditLogs] = useState([]);
  const [routingStats, setRoutingStats] = useState(null);
  const [activeTab, setActiveTab] = useState('overview');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const wsRef = useRef(null);

  const fetchAnalytics = async () => {
    try {
      const response = await axios.get(`${API_BASE_URL}/analytics`, {
        headers: getAuthHeaders()
      });
      setAnalytics(response.data);
      setError('');
    } catch (err) {
      setError('Failed to load analytics');
      console.error('Analytics error:', err);
    } finally {
      setLoading(false);
    }
  };

  const fetchAuditLogs = async () => {
    try {
      const response = await axios.get(`${API_BASE_URL}/governance/audit-logs`, {
        headers: getAuthHeaders()
      });
      setAuditLogs(response.data);
    } catch (err) {
      console.error('Failed to load audit logs:', err);
    }
  };

  /**
   * Fetches routing telemetry from two endpoints in parallel:
   *  - /analytics/routing-stats        → ROI, cache, routing distribution, compression
   *  - /analytics/routing-stats/daily  → 7-day daily cache hit trend for the Line Chart
   *
   * Results are merged so `routingStats.cache.daily_hits` is always populated
   * from the authoritative /daily source before setting state.
   */
  const fetchRoutingStats = async () => {
    try {
      const [statsRes, dailyRes] = await Promise.allSettled([
        axios.get(`${API_BASE_URL}/analytics/routing-stats`, { headers: getAuthHeaders() }),
        axios.get(`${API_BASE_URL}/analytics/routing-stats/daily?days=7`, { headers: getAuthHeaders() }),
      ]);

      if (statsRes.status === 'fulfilled') {
        const stats = statsRes.value.data;
        if (dailyRes.status === 'fulfilled') {
          stats.cache = {
            ...stats.cache,
            daily_hits: dailyRes.value.data?.daily_hits ?? [],
          };
        }
        setRoutingStats(stats);
      }
    } catch (err) {
      // Degrade gracefully — routing stats are non-critical
      console.warn('Routing stats unavailable:', err);
    }
  };

  const downloadAuditCSV = async () => {
    try {
      const headers = getAuthHeaders();
      const response = await fetch(`${API_BASE_URL}/governance/audit-logs?format=csv`, {
        headers
      });
      const blob = await response.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `audit_logs_${new Date().toISOString().split('T')[0]}.csv`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      console.error('Download failed:', err);
    }
  };

  useEffect(() => {
    fetchAnalytics();
    fetchRoutingStats();
    if (activeTab === 'audit') {
      fetchAuditLogs();
    }

    // Set up WebSocket connection for real-time updates
    if (isAuthenticated && session?.access_token) {
      // WebSocket secure auth: send token via subprotocol instead of URL
      const wsProtocols = ['auth.bearer', `auth.token.${session.access_token}`];
      wsRef.current = new WebSocket(`${WS_BASE_URL}/ws/analytics`, wsProtocols);

      wsRef.current.onmessage = (event) => {
        const data = JSON.parse(event.data);
        if (data.type === 'analytics_update') {
          setAnalytics(prev => ({
            ...prev,
            ...data.data
          }));
        }
      };

      wsRef.current.onerror = (err) => {
        console.error('WebSocket error:', err);
      };

      return () => {
        if (wsRef.current) {
          wsRef.current.close();
          wsRef.current = null;
        }
      };
    }
  }, [isAuthenticated, session?.access_token, activeTab]);

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-indigo-600"></div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="bg-red-50 border border-red-200 rounded-md p-4">
        <div className="text-red-800">{error}</div>
      </div>
    );
  }

  if (!analytics) {
    return null;
  }

  // Prepare data for charts
  const taskTypeData = Object.entries(analytics.analytics?.task_type_distribution || {}).map(
    ([name, value]) => ({ name, value })
  );

  const feedbackData = Object.entries(analytics.feedback_stats?.rating_distribution || {}).map(
    ([rating, count]) => ({ rating: `${rating}★`, count })
  );

  const COLORS = ['#8884d8', '#82ca9d', '#ffc658', '#ff7c7c', '#8dd1e1'];

  return (
    <div className="space-y-6">
      {/* Tab Navigation */}
      <div className="flex border-b border-gray-200">
        <button
          onClick={() => setActiveTab('overview')}
          className={`py-4 px-6 text-sm font-medium border-b-2 transition-colors ${
            activeTab === 'overview'
              ? 'border-indigo-600 text-indigo-600'
              : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
          }`}
        >
          Overview
        </button>
        <button
          onClick={() => setActiveTab('router')}
          className={`py-4 px-6 text-sm font-medium border-b-2 transition-colors ${
            activeTab === 'router'
              ? 'border-cyan-500 text-cyan-400'
              : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
          }`}
        >
          🚀 AI Router
        </button>
        <button
          onClick={() => setActiveTab('roi')}
          className={`py-4 px-6 text-sm font-medium border-b-2 transition-colors ${
            activeTab === 'roi'
              ? 'border-emerald-600 text-emerald-600'
              : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
          }`}
        >
          💰 Token Savings
        </button>
        <button
          onClick={() => setActiveTab('audit')}
          className={`py-4 px-6 text-sm font-medium border-b-2 transition-colors ${
            activeTab === 'audit'
              ? 'border-indigo-600 text-indigo-600'
              : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
          }`}
        >
          Enterprise Audit Trail
        </button>
      </div>

      {activeTab === 'overview' ? (
        <>
          {/* Header */}
          <div className="flex items-center justify-between">
            <h2 className="text-2xl font-bold text-gray-900">Analytics Dashboard</h2>
            <div className="flex items-center text-green-600">
              <Activity className="h-5 w-5 mr-2" />
              <span className="text-sm">Live Updates</span>
            </div>
          </div>

          {/* Key Metrics */}
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
            <div className="bg-white p-6 rounded-lg shadow">
              <div className="flex items-center">
                <div className="p-2 bg-blue-100 rounded-lg">
                  <MessageSquare className="h-6 w-6 text-blue-600" />
                </div>
                <div className="ml-4">
                  <p className="text-sm font-medium text-gray-600">Total Analyses</p>
                  <p className="text-2xl font-bold text-gray-900">
                    {analytics.analytics?.total_analyses || 0}
                  </p>
                </div>
              </div>
            </div>

            <div className="bg-white p-6 rounded-lg shadow">
              <div className="flex items-center">
                <div className="p-2 bg-green-100 rounded-lg">
                  <TrendingUp className="h-6 w-6 text-green-600" />
                </div>
                <div className="ml-4">
                  <p className="text-sm font-medium text-gray-600">Avg Score</p>
                  <p className="text-2xl font-bold text-gray-900">
                    {analytics.analytics?.average_score?.toFixed(1) || '0.0'}
                  </p>
                </div>
              </div>
            </div>

            <div className="bg-white p-6 rounded-lg shadow">
              <div className="flex items-center">
                <div className="p-2 bg-yellow-100 rounded-lg">
                  <Star className="h-6 w-6 text-yellow-600" />
                </div>
                <div className="ml-4">
                  <p className="text-sm font-medium text-gray-600">Avg Rating</p>
                  <p className="text-2xl font-bold text-gray-900">
                    {analytics.feedback_stats?.average_rating?.toFixed(1) || '0.0'}
                  </p>
                </div>
              </div>
            </div>

            <div className="bg-white p-6 rounded-lg shadow">
              <div className="flex items-center">
                <div className="p-2 bg-purple-100 rounded-lg">
                  <Users className="h-6 w-6 text-purple-600" />
                </div>
                <div className="ml-4">
                  <p className="text-sm font-medium text-gray-600">Total Feedback</p>
                  <p className="text-2xl font-bold text-gray-900">
                    {analytics.feedback_stats?.total_feedback || 0}
                  </p>
                </div>
              </div>
            </div>
          </div>

          {/* Charts */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <div className="bg-white p-6 rounded-lg shadow">
              <h3 className="text-lg font-medium text-gray-900 mb-4">Task Types</h3>
              <ResponsiveContainer width="100%" height={300}>
                <PieChart>
                  <Pie
                    data={taskTypeData}
                    cx="50%"
                    cy="50%"
                    labelLine={false}
                    label={({ name, percent }) => `${name} ${(percent * 100).toFixed(0)}%`}
                    outerRadius={80}
                    fill="#8884d8"
                    dataKey="value"
                  >
                    {taskTypeData.map((entry, index) => (
                      <Cell key={`cell-${index}`} fill={COLORS[index % COLORS.length]} />
                    ))}
                  </Pie>
                  <Tooltip />
                </PieChart>
              </ResponsiveContainer>
            </div>

            <div className="bg-white p-6 rounded-lg shadow">
              <h3 className="text-lg font-medium text-gray-900 mb-4">Feedback Ratings</h3>
              <ResponsiveContainer width="100%" height={300}>
                <BarChart data={feedbackData}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="rating" />
                  <YAxis />
                  <Tooltip />
                  <Bar dataKey="count" fill="#8884d8" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          <ObservabilityDashboard />
        </>
      ) : activeTab === 'router' ? (
        <div className="space-y-0">
          <RouterSavingsDashboard />
        </div>
      ) : activeTab === 'roi' ? (
        <div className="space-y-6">
          <div className="flex items-center justify-between">
            <h2 className="text-2xl font-bold text-gray-900 flex items-center">
              <Zap className="h-7 w-7 mr-2 text-emerald-500" />
              Efficiency Tax - Your Savings Dashboard
            </h2>
            <span className="text-sm text-gray-500">How much our engine saved you vs raw prompts</span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
            <div className="bg-gradient-to-br from-emerald-50 to-green-100 p-6 rounded-xl border border-emerald-200 shadow">
              <p className="text-sm font-semibold text-emerald-700">USD Saved (This Month)</p>
              <p className="text-3xl font-black text-emerald-800">${(routingStats?.roi?.cost_saved_usd ?? 0).toFixed(2)}</p>
              <p className="text-xs text-emerald-600 mt-1">via semantic cache + pruning</p>
            </div>
            <div className="bg-gradient-to-br from-blue-50 to-indigo-100 p-6 rounded-xl border border-blue-200 shadow">
              <p className="text-sm font-semibold text-indigo-700">Tokens Saved</p>
              <p className="text-3xl font-black text-indigo-800">{(routingStats?.roi?.tokens_saved ?? 0).toLocaleString()}</p>
              <p className="text-xs text-indigo-600 mt-1">tokens never sent to LLM API</p>
            </div>
            <div className="bg-gradient-to-br from-violet-50 to-purple-100 p-6 rounded-xl border border-violet-200 shadow">
              <p className="text-sm font-semibold text-purple-700">Cache Hit Rate</p>
              <p className="text-3xl font-black text-purple-800">{((routingStats?.cache?.hit_rate ?? 0) * 100).toFixed(1)}%</p>
              <p className="text-xs text-purple-600 mt-1">L1 exact + L2 semantic hits</p>
            </div>
            <div className="bg-gradient-to-br from-amber-50 to-yellow-100 p-6 rounded-xl border border-amber-200 shadow">
              <p className="text-sm font-semibold text-amber-700">Avg Compression</p>
              <p className="text-3xl font-black text-amber-800">{((routingStats?.compression?.avg_ratio ?? 0) * 100).toFixed(0)}%</p>
              <p className="text-xs text-amber-600 mt-1">context removed pre-inference</p>
            </div>
          </div>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <div className="bg-white p-6 rounded-xl shadow border border-gray-100">
              <h3 className="text-lg font-semibold text-gray-900 mb-1">Model Routing Distribution</h3>
              <p className="text-xs text-gray-500 mb-4">Cheaper tiers = higher margins. 70% cheap is the target.</p>
              <ResponsiveContainer width="100%" height={280}>
                <PieChart>
                  <Pie
                    data={[
                      { name: 'Cheap', value: routingStats?.routing?.cheap_pct ?? 0 },
                      { name: 'Mid',   value: routingStats?.routing?.mid_pct   ?? 0 },
                      { name: 'High',  value: routingStats?.routing?.high_pct  ?? 0 },
                    ]}
                    cx="50%"
                    cy="50%"
                    innerRadius={60}
                    outerRadius={100}
                    paddingAngle={4}
                    dataKey="value"
                  >
                    <Cell fill="#10b981" />
                    <Cell fill="#6366f1" />
                    <Cell fill="#f59e0b" />
                  </Pie>
                  <Tooltip />
                  <Legend />
                </PieChart>
              </ResponsiveContainer>
            </div>
            <div className="bg-white p-6 rounded-xl shadow border border-gray-100">
              <h3 className="text-lg font-semibold text-gray-900 mb-1">Cache Hit Trend (7 days)</h3>
              <p className="text-xs text-gray-500 mb-4">Higher hits = more zero-cost answers.</p>
              <ResponsiveContainer width="100%" height={280}>
                <LineChart data={routingStats?.cache?.daily_hits ?? []}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="date" />
                  <YAxis />
                  <Tooltip />
                  <Line type="monotone" dataKey="l1_hits" stroke="#10b981" name="L1 Exact"    strokeWidth={2} dot={false} />
                  <Line type="monotone" dataKey="l2_hits" stroke="#6366f1" name="L2 Semantic" strokeWidth={2} dot={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>
        </div>
      ) : (
        <div className="space-y-6">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-2xl font-bold text-gray-900 flex items-center">
                <Shield className="h-7 w-7 mr-2 text-indigo-600" />
                Audit Trail &amp; Compliance
              </h2>
              <p className="text-sm text-gray-500">Full immutable record of all system modifications and user activity.</p>
            </div>
            <button
              onClick={downloadAuditCSV}
              className="flex items-center px-4 py-2 bg-indigo-600 text-white rounded-lg hover:bg-indigo-700 transition"
            >
              <Download className="h-5 w-5 mr-2" />
              Export CSV
            </button>
          </div>

          <div className="bg-white rounded-lg shadow overflow-hidden">
            <table className="min-w-full divide-y divide-gray-200">
              <thead className="bg-gray-50">
                <tr>
                  <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Timestamp</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Action</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Resource</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Details</th>
                </tr>
              </thead>
              <tbody className="bg-white divide-y divide-gray-200">
                {auditLogs.length > 0 ? (
                  auditLogs.map((log) => (
                    <tr key={log.id} className="hover:bg-gray-50 transition-colors">
                      <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">
                        {new Date(log.created_at).toLocaleString()}
                      </td>
                      <td className="px-6 py-4 whitespace-nowrap">
                        <span className={`px-2 inline-flex text-xs leading-5 font-semibold rounded-full ${
                          log.action.includes('error')   ? 'bg-red-100 text-red-800' :
                          log.action.includes('upgrade') ? 'bg-green-100 text-green-800' :
                          'bg-blue-100 text-blue-800'
                        }`}>
                          {log.action}
                        </span>
                      </td>
                      <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-900">
                        {log.resource_type} <span className="text-gray-400 text-xs">({log.resource_id})</span>
                      </td>
                      <td className="px-6 py-4 text-sm text-gray-500 font-mono text-xs max-w-xs truncate">
                        {JSON.stringify(log.details)}
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan="4" className="px-6 py-10 text-center text-gray-500">
                      No audit logs found for this period.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};

export default AnalyticsDashboard;
