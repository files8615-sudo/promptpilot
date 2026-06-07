import React, { useState, useEffect } from 'react';
import { Activity, ShieldCheck, DollarSign, AlertCircle, Globe } from 'lucide-react';
import { API_BASE_URL } from '../../config';
import { useAuth } from '../../contexts/AuthContext';
import { motion } from 'framer-motion';
import { AreaChart, Area, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';

export default function DashboardView() {
  const { getAuthHeaders } = useAuth();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    async function fetchDashboard() {
      try {
        const response = await fetch(`${API_BASE_URL}/v2/ecosystem/workspace/dashboard`, {
          headers: getAuthHeaders(),
        });
        if (response.ok) {
          const json = await response.json();
          setData(json);
        }
      } catch (err) {
        console.error('Failed to fetch dashboard', err);
      } finally {
        setLoading(false);
      }
    }
    fetchDashboard();
  }, [getAuthHeaders]);

  if (loading) {
    return (
      <div className="min-h-screen bg-app-dark flex items-center justify-center">
        <div className="h-8 w-8 animate-spin rounded-full border-b-2 border-indigo-500" />
      </div>
    );
  }

  if (!data) {
    return (
      <div className="min-h-screen bg-app-dark flex items-center justify-center">
        <div className="text-secondary">No data available.</div>
      </div>
    );
  }

  const metrics = data;

  // Mock chart data
  const chartData = [
    { name: 'Mon', cost: 4000, volume: 2400 },
    { name: 'Tue', cost: 3000, volume: 1398 },
    { name: 'Wed', cost: 2000, volume: 9800 },
    { name: 'Thu', cost: 2780, volume: 3908 },
    { name: 'Fri', cost: 1890, volume: 4800 },
    { name: 'Sat', cost: 2390, volume: 3800 },
    { name: 'Sun', cost: 3490, volume: 4300 },
  ];

  const container = {
    hidden: { opacity: 0 },
    show: {
      opacity: 1,
      transition: {
        staggerChildren: 0.1
      }
    }
  };

  const item = {
    hidden: { opacity: 0, y: 20 },
    show: { opacity: 1, y: 0, transition: { type: "spring", stiffness: 300, damping: 24 } }
  };

  return (
    <div className="min-h-screen bg-app-dark text-white p-8 relative overflow-hidden">
      {/* Background Decor */}
      <div className="absolute inset-0 noise-overlay pointer-events-none" />
      <div className="absolute inset-0 grid-pattern pointer-events-none opacity-40" />
      <div className="absolute top-0 left-1/2 -translate-x-1/2 w-full h-[500px] spotlight pointer-events-none" />

      <motion.div 
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        transition={{ duration: 0.6 }}
        className="max-w-6xl mx-auto relative z-10"
      >
        <header className="mb-10 flex items-center justify-between">
          <div>
            <h1 className="text-display text-gradient mb-2">Cognitive Ecosystem</h1>
            <p className="text-secondary text-heading opacity-80">Extreme Simplicity Dashboard</p>
          </div>
          <div className="flex items-center gap-4">
            <span className="badge badge-brand">
              <Globe className="w-3 h-3 mr-1" />
              {metrics.active_regions.join(', ') || 'Global'}
            </span>
            <div className="status-dot">
              <div className="w-3 h-3 rounded-full bg-emerald-500" />
            </div>
            <span className="text-sm font-medium text-emerald-400">System Healthy</span>
          </div>
        </header>

        {/* Metrics Grid */}
        <motion.div 
          variants={container}
          initial="hidden"
          animate="show"
          className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6 mb-8"
        >
          {/* Cost Card */}
          <motion.div variants={item} className="card-glass p-6">
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-sm font-medium text-secondary">Total Monthly Cost</h3>
              <div className="w-8 h-8 rounded-full bg-indigo-500/10 flex items-center justify-center text-indigo-400">
                <DollarSign className="w-4 h-4" />
              </div>
            </div>
            <div className="text-3xl font-bold text-num text-white mb-1">
              ${metrics.monthly_cost_usd.toLocaleString(undefined, { minimumFractionDigits: 2 })}
            </div>
            <p className="text-xs text-emerald-400 font-medium">Within budget bounds</p>
          </motion.div>

          {/* Reputation Card */}
          <motion.div variants={item} className="card-glass p-6">
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-sm font-medium text-secondary">Reputation Score</h3>
              <div className="w-8 h-8 rounded-full bg-emerald-500/10 flex items-center justify-center text-emerald-400">
                <ShieldCheck className="w-4 h-4" />
              </div>
            </div>
            <div className="text-3xl font-bold text-num text-white mb-1">
              {(metrics.reputation_score * 100).toFixed(0)} / 100
            </div>
            <p className="text-xs text-secondary font-medium">Elite Trust Tier</p>
          </motion.div>

          {/* Health Card */}
          <motion.div variants={item} className="card-glass p-6">
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-sm font-medium text-secondary">System Load</h3>
              <div className="w-8 h-8 rounded-full bg-blue-500/10 flex items-center justify-center text-blue-400">
                <Activity className="w-4 h-4" />
              </div>
            </div>
            <div className="text-3xl font-bold text-num text-white mb-1">Normal</div>
            <p className="text-xs text-secondary font-medium">Auto-scaling active</p>
          </motion.div>

          {/* Incidents Card */}
          <motion.div variants={item} className="card-glass p-6">
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-sm font-medium text-secondary">Active Incidents</h3>
              <div className={`w-8 h-8 rounded-full flex items-center justify-center ${metrics.active_incidents > 0 ? 'bg-amber-500/10 text-amber-400' : 'bg-emerald-500/10 text-emerald-400'}`}>
                <AlertCircle className="w-4 h-4" />
              </div>
            </div>
            <div className="text-3xl font-bold text-num text-white mb-1">
              {metrics.active_incidents}
            </div>
            <p className="text-xs text-secondary font-medium">
              {metrics.active_incidents === 0 ? 'All clear' : 'Requires operator review'}
            </p>
          </motion.div>
        </motion.div>

        {/* Charts Row */}
        <motion.div 
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.4, duration: 0.5 }}
          className="grid grid-cols-1 lg:grid-cols-3 gap-6 mb-8"
        >
          <div className="col-span-1 lg:col-span-2 card-glass p-6">
            <h3 className="text-lg font-bold mb-6">Compute Cost vs Token Volume</h3>
            <div className="h-[250px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={chartData} margin={{ top: 10, right: 30, left: 0, bottom: 0 }}>
                  <defs>
                    <linearGradient id="colorCost" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#6366f1" stopOpacity={0.3}/>
                      <stop offset="95%" stopColor="#6366f1" stopOpacity={0}/>
                    </linearGradient>
                  </defs>
                  <XAxis dataKey="name" stroke="#64748b" tick={{fill: '#94a3b8', fontSize: 12}} tickLine={false} axisLine={false} />
                  <YAxis stroke="#64748b" tick={{fill: '#94a3b8', fontSize: 12}} tickLine={false} axisLine={false} />
                  <Tooltip 
                    contentStyle={{ backgroundColor: 'rgba(15, 23, 42, 0.9)', border: '1px solid rgba(99, 102, 241, 0.2)', borderRadius: '8px' }}
                    itemStyle={{ color: '#e2e8f0' }}
                  />
                  <Area type="monotone" dataKey="cost" stroke="#6366f1" strokeWidth={2} fillOpacity={1} fill="url(#colorCost)" />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </div>
          
          <div className="col-span-1 card-glass p-6 flex flex-col justify-between relative overflow-hidden group">
            <div className="absolute -right-8 -top-8 w-32 h-32 bg-indigo-500/10 rounded-full blur-2xl group-hover:bg-indigo-500/20 transition-all duration-500" />
            <div>
              <h3 className="text-lg font-bold mb-2">Cost Futures Projection</h3>
              <p className="text-sm text-secondary mb-6">Based on current trajectory, margin will improve by 2.4% next month due to semantic cache hits.</p>
            </div>
            <div className="mt-auto">
              <div className="text-4xl font-bold text-white mb-2 text-num">44.8%</div>
              <div className="flex items-center gap-2">
                <div className="h-1.5 w-full bg-bg-raised rounded-full overflow-hidden">
                  <motion.div 
                    initial={{ width: 0 }}
                    animate={{ width: '44.8%' }}
                    transition={{ delay: 0.8, duration: 1 }}
                    className="h-full bg-indigo-500 rounded-full"
                  />
                </div>
                <span className="text-xs text-secondary font-medium shrink-0">Target: 50%</span>
              </div>
            </div>
          </div>
        </motion.div>

        {/* Quick Actions */}
        <motion.div 
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.6, duration: 0.5 }}
          className="card-glow p-8"
        >
          <h2 className="text-lg font-bold mb-4">Operator Actions</h2>
          <div className="flex flex-wrap gap-4">
            <button className="btn-primary btn-shimmer">
              <Activity className="w-4 h-4" />
              View Digital Twin
            </button>
            <button className="btn-secondary btn-secondary-dark">
              <ShieldCheck className="w-4 h-4" />
              Export SOC2 Ledger
            </button>
            <button className="btn-secondary btn-secondary-dark">
              Configure Fallbacks
            </button>
          </div>
        </motion.div>

      </motion.div>
    </div>
  );
}
