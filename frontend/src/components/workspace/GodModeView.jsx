import React, { useState, useEffect } from 'react';
import { Eye, Network, Zap, ShieldCheck, Globe, Activity, TrendingUp, Crosshair } from 'lucide-react';
import { motion } from 'framer-motion';
import { AreaChart, Area, XAxis, YAxis, CartesianGrid, Tooltip as RechartsTooltip, ResponsiveContainer, LineChart, Line } from 'recharts';

export default function GodModeView() {
  const [data, setData] = useState({
    traffic: [],
    swarmLoad: [],
  });

  useEffect(() => {
    // Generate dummy data for the dense charts
    const trafficData = Array.from({ length: 24 }).map((_, i) => ({
      time: `${i}:00`,
      openai: Math.floor(Math.random() * 500) + 200,
      anthropic: Math.floor(Math.random() * 400) + 100,
      cache: Math.floor(Math.random() * 800) + 400,
    }));
    
    const swarmData = Array.from({ length: 15 }).map((_, i) => ({
      time: `T-${15-i}s`,
      nodes: Math.floor(Math.random() * 100) + 20,
    }));

    setData({ traffic: trafficData, swarmLoad: swarmData });
  }, []);

  return (
    <div className="min-h-screen bg-[#050505] text-white p-4 lg:p-8 relative overflow-hidden font-sans">
      {/* Intense Sci-Fi Backgrounds */}
      <div className="absolute inset-0 noise-overlay pointer-events-none opacity-40" />
      <div className="absolute inset-0 grid-pattern pointer-events-none opacity-20" />
      <div className="absolute top-1/2 left-1/2 transform -translate-x-1/2 -translate-y-1/2 w-[800px] h-[800px] bg-indigo-900/10 blur-[120px] rounded-full pointer-events-none" />

      <div className="max-w-[1600px] mx-auto relative z-10 animate-fade-in flex flex-col h-full">
        <header className="mb-6 flex justify-between items-end">
          <div className="flex items-center gap-4">
            <div className="w-12 h-12 rounded-xl bg-purple-500/20 border-2 border-purple-500/50 flex items-center justify-center shadow-[0_0_30px_rgba(168,85,247,0.4)]">
              <Eye className="w-6 h-6 text-purple-400" />
            </div>
            <div>
              <h1 className="text-3xl font-black text-transparent bg-clip-text bg-gradient-to-r from-purple-400 via-indigo-400 to-cyan-400 tracking-tight uppercase">
                Executive God Mode
              </h1>
              <p className="text-secondary text-xs font-mono tracking-widest mt-1 flex items-center gap-2">
                <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
                ALL COGNITIVE SYSTEMS ONLINE
              </p>
            </div>
          </div>
          <div className="hidden lg:flex gap-6 text-right">
            <div>
              <div className="text-[10px] text-secondary font-mono uppercase">Global Precision</div>
              <div className="text-xl font-black text-emerald-400 font-mono">99.998%</div>
            </div>
            <div>
              <div className="text-[10px] text-secondary font-mono uppercase">Total Nodes</div>
              <div className="text-xl font-black text-cyan-400 font-mono">1,402</div>
            </div>
          </div>
        </header>

        {/* 4-Quadrant Layout */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 h-[calc(100vh-140px)] min-h-[800px]">
          
          {/* Q1: Autonomous Routing Matrix */}
          <div className="card-glass p-5 flex flex-col relative overflow-hidden group hover:border-indigo-500/40 transition-colors">
            <div className="absolute top-0 right-0 w-32 h-32 bg-indigo-500/10 blur-[50px] group-hover:bg-indigo-500/20 transition-colors" />
            <div className="flex justify-between items-center mb-4">
              <h2 className="text-sm font-bold uppercase tracking-wider flex items-center gap-2">
                <Crosshair className="w-4 h-4 text-indigo-400" /> Routing Matrix
              </h2>
              <span className="badge badge-indigo">Auto-Scaling</span>
            </div>
            
            <div className="flex-1 min-h-[200px]">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={data.traffic} margin={{ top: 10, right: 0, left: -20, bottom: 0 }}>
                  <defs>
                    <linearGradient id="colorCache" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#10b981" stopOpacity={0.3}/>
                      <stop offset="95%" stopColor="#10b981" stopOpacity={0}/>
                    </linearGradient>
                    <linearGradient id="colorOai" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#8b5cf6" stopOpacity={0.3}/>
                      <stop offset="95%" stopColor="#8b5cf6" stopOpacity={0}/>
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="#ffffff10" vertical={false} />
                  <XAxis dataKey="time" stroke="#ffffff40" fontSize={10} tickLine={false} axisLine={false} />
                  <YAxis stroke="#ffffff40" fontSize={10} tickLine={false} axisLine={false} />
                  <RechartsTooltip 
                    contentStyle={{ backgroundColor: '#0a0a0a', borderColor: '#ffffff20', borderRadius: '8px', fontSize: '12px' }}
                    itemStyle={{ color: '#fff' }}
                  />
                  <Area type="monotone" dataKey="cache" stroke="#10b981" fillOpacity={1} fill="url(#colorCache)" strokeWidth={2} />
                  <Area type="monotone" dataKey="openai" stroke="#8b5cf6" fillOpacity={1} fill="url(#colorOai)" strokeWidth={2} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Q2: Swarm Execution DAGs */}
          <div className="card-glass p-5 flex flex-col relative overflow-hidden group hover:border-purple-500/40 transition-colors">
            <div className="absolute top-0 right-0 w-32 h-32 bg-purple-500/10 blur-[50px] group-hover:bg-purple-500/20 transition-colors" />
            <div className="flex justify-between items-center mb-4">
              <h2 className="text-sm font-bold uppercase tracking-wider flex items-center gap-2">
                <Network className="w-4 h-4 text-purple-400" /> Swarm DAGs
              </h2>
              <span className="text-[10px] text-purple-400 font-mono animate-pulse">124 ACTIVE PIPELINES</span>
            </div>

            <div className="flex-1 grid grid-cols-2 gap-4">
              <div className="flex flex-col gap-2">
                <div className="bg-[#111] border border-border-faint rounded-lg p-3">
                  <div className="flex justify-between items-center mb-2">
                    <span className="text-xs font-mono text-purple-300">swarm-req-a91</span>
                    <Activity className="w-3 h-3 text-emerald-400" />
                  </div>
                  <div className="w-full bg-slate-800 rounded-full h-1.5">
                    <div className="bg-gradient-to-r from-purple-500 to-emerald-400 h-1.5 rounded-full" style={{ width: '85%' }}></div>
                  </div>
                </div>
                <div className="bg-[#111] border border-border-faint rounded-lg p-3">
                  <div className="flex justify-between items-center mb-2">
                    <span className="text-xs font-mono text-purple-300">swarm-req-a92</span>
                    <Activity className="w-3 h-3 text-emerald-400" />
                  </div>
                  <div className="w-full bg-slate-800 rounded-full h-1.5">
                    <div className="bg-gradient-to-r from-purple-500 to-emerald-400 h-1.5 rounded-full" style={{ width: '45%' }}></div>
                  </div>
                </div>
                <div className="bg-[#111] border border-border-faint rounded-lg p-3">
                  <div className="flex justify-between items-center mb-2">
                    <span className="text-xs font-mono text-purple-300">swarm-req-a93</span>
                    <Activity className="w-3 h-3 text-emerald-400" />
                  </div>
                  <div className="w-full bg-slate-800 rounded-full h-1.5">
                    <div className="bg-gradient-to-r from-purple-500 to-emerald-400 h-1.5 rounded-full" style={{ width: '20%' }}></div>
                  </div>
                </div>
              </div>
              
              <div className="h-full min-h-[150px]">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={data.swarmLoad}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#ffffff05" vertical={false} />
                    <Line type="stepAfter" dataKey="nodes" stroke="#a855f7" strokeWidth={2} dot={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>

          {/* Q3: Global Federation Topology */}
          <div className="card-glass p-5 flex flex-col relative overflow-hidden group hover:border-cyan-500/40 transition-colors">
            <div className="absolute top-0 right-0 w-32 h-32 bg-cyan-500/10 blur-[50px] group-hover:bg-cyan-500/20 transition-colors" />
            <div className="flex justify-between items-center mb-4">
              <h2 className="text-sm font-bold uppercase tracking-wider flex items-center gap-2">
                <Globe className="w-4 h-4 text-cyan-400" /> Global Federation
              </h2>
              <span className="badge badge-cyan">Self-Healing Armed</span>
            </div>

            <div className="flex-1 bg-[radial-gradient(ellipse_at_center,_var(--tw-gradient-stops))] from-cyan-900/10 via-transparent to-transparent rounded-xl border border-cyan-500/10 relative p-4 flex items-center justify-center">
               <div className="absolute inset-0 bg-grid-pattern opacity-10"></div>
               <div className="grid grid-cols-3 gap-6 w-full z-10">
                 <div className="text-center p-3 border border-cyan-500/20 bg-cyan-500/5 rounded-lg">
                   <ShieldCheck className="w-6 h-6 text-cyan-400 mx-auto mb-2" />
                   <div className="text-[10px] font-mono text-cyan-200">US-EAST (CORE)</div>
                 </div>
                 <div className="text-center p-3 border border-emerald-500/20 bg-emerald-500/5 rounded-lg relative top-8">
                   <Zap className="w-6 h-6 text-emerald-400 mx-auto mb-2" />
                   <div className="text-[10px] font-mono text-emerald-200">EU-WEST (SATELLITE)</div>
                 </div>
                 <div className="text-center p-3 border border-cyan-500/20 bg-cyan-500/5 rounded-lg">
                   <ShieldCheck className="w-6 h-6 text-cyan-400 mx-auto mb-2" />
                   <div className="text-[10px] font-mono text-cyan-200">AP-SOUTH (EDGE)</div>
                 </div>
               </div>
            </div>
          </div>

          {/* Q4: Real-time Economics */}
          <div className="card-glass p-5 flex flex-col relative overflow-hidden group hover:border-emerald-500/40 transition-colors">
            <div className="absolute top-0 right-0 w-32 h-32 bg-emerald-500/10 blur-[50px] group-hover:bg-emerald-500/20 transition-colors" />
            <div className="flex justify-between items-center mb-4">
              <h2 className="text-sm font-bold uppercase tracking-wider flex items-center gap-2">
                <TrendingUp className="w-4 h-4 text-emerald-400" /> Ecosystem Economics
              </h2>
            </div>

            <div className="flex-1 grid grid-cols-2 gap-4">
              <div className="bg-[#111] rounded-xl border border-border-faint p-4 flex flex-col justify-center">
                <div className="text-[10px] text-secondary font-mono uppercase mb-2">Real-Time Burn Rate</div>
                <div className="text-3xl font-black text-white font-mono">$0.042<span className="text-sm text-secondary">/sec</span></div>
                <div className="mt-2 text-xs text-emerald-400 font-bold">+28% margin vs baseline</div>
              </div>
              <div className="bg-[#111] rounded-xl border border-border-faint p-4 flex flex-col justify-center">
                <div className="text-[10px] text-secondary font-mono uppercase mb-2">Semantic Savings</div>
                <div className="text-3xl font-black text-white font-mono">$1,204<span className="text-sm text-secondary">.50</span></div>
                <div className="mt-2 text-xs text-indigo-400 font-bold">14.2M tokens avoided</div>
              </div>
            </div>
          </div>

        </div>
      </div>
    </div>
  );
}
