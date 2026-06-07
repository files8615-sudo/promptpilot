import React, { useState, useEffect } from 'react';
import { Globe, ShieldCheck, Activity, Cpu, Radio, Zap, AlertTriangle, ShieldAlert } from 'lucide-react';
import { motion } from 'framer-motion';
import { API_BASE_URL } from '../../config';
import { useAuth } from '../../contexts/AuthContext';

export default function FederationRegistryView() {
  const [nodes, setNodes] = useState([]);
  
  const { getAuthHeaders } = useAuth();
  
  useEffect(() => {
    let abortController = new AbortController();
    
    const connectStream = async () => {
      try {
        const response = await fetch(`${API_BASE_URL}/v3-autonomy/federation-status`, {
          headers: getAuthHeaders(),
          signal: abortController.signal
        });
        
        if (!response.ok) throw new Error('Failed to connect to federation stream');
        
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        
        // eslint-disable-next-line no-constant-condition
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          
          const chunk = decoder.decode(value);
          const lines = chunk.split('\n');
          for (let i = 0; i < lines.length; i++) {
            if (lines[i].startsWith('data: ')) {
              const dataStr = lines[i].replace('data: ', '');
              if (dataStr.trim() === '') continue;
              try {
                const data = JSON.parse(dataStr);
                if (data.nodes) {
                  const mappedNodes = data.nodes.map((n, idx) => ({
                    id: `node-${idx}`,
                    region: n.region.toUpperCase(),
                    status: n.health_status === 'healthy' ? 'active' : 'degraded',
                    trustScore: n.local_trust_score,
                    modalities: n.active_modal_streams,
                    load: Math.floor(Math.random() * 100) // Keep load dynamic for demo
                  }));
                  setNodes(mappedNodes);
                }
              } catch(e) {
                // ignore
              }
            }
          }
        }
      } catch (err) {
        if (err.name === 'AbortError') return;
        console.error('Failed to fetch federation status:', err);
        // Reconnect after 5 seconds
        setTimeout(connectStream, 5000);
      }
    };
    
    connectStream();
    
    return () => {
      abortController.abort();
    };
  }, [getAuthHeaders]);

  return (
    <div className="min-h-screen bg-app-dark text-white p-8 relative overflow-hidden">
      <div className="absolute inset-0 noise-overlay pointer-events-none" />
      <div className="absolute inset-0 grid-pattern pointer-events-none opacity-40" />

      <div className="max-w-7xl mx-auto relative z-10 animate-fade-in">
        <header className="mb-10 flex flex-col gap-2">
          <div className="flex items-center gap-3">
            <Globe className="w-8 h-8 text-cyan-400" />
            <h1 className="text-heading text-gradient-cyan">Federation Registry</h1>
          </div>
          <p className="text-secondary text-sm">Global Edge Topologies & Zero-Trust Satellite Validation</p>
        </header>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* Topology Map (Visual) */}
          <div className="col-span-1 lg:col-span-2 card-glass p-8 min-h-[500px] relative overflow-hidden flex flex-col">
            <div className="absolute top-0 inset-x-0 h-1 bg-gradient-to-r from-cyan-500 via-indigo-500 to-emerald-500" />
            
            <div className="flex justify-between items-center mb-6 z-10">
              <h2 className="text-lg font-bold text-white flex items-center gap-2">
                <Radio className="w-5 h-5 text-cyan-400" /> Global Edge Network
              </h2>
              <div className="flex gap-2">
                <span className="badge badge-emerald">System Nominal</span>
              </div>
            </div>

            {/* Simulated Node Map Visualization */}
            <div className="flex-1 relative flex items-center justify-center border border-border-faint rounded-xl bg-bg-base overflow-hidden">
              <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_center,_var(--tw-gradient-stops))] from-cyan-900/20 via-app-dark to-app-dark pointer-events-none" />
              
              <div className="w-full h-full relative p-8">
                {/* Central Hub */}
                <div className="absolute top-1/2 left-1/2 transform -translate-x-1/2 -translate-y-1/2 flex flex-col items-center">
                  <div className="w-16 h-16 rounded-full bg-indigo-500/20 border-2 border-indigo-500/50 flex items-center justify-center relative z-20 shadow-[0_0_30px_rgba(99,102,241,0.4)]">
                     <Cpu className="w-8 h-8 text-indigo-400" />
                  </div>
                  <span className="mt-2 text-xs font-mono text-indigo-300">CORE_ROUTER</span>
                </div>

                {/* Connecting lines - visual only */}
                <svg className="absolute inset-0 w-full h-full pointer-events-none opacity-30 z-10">
                   <line x1="50%" y1="50%" x2="20%" y2="30%" stroke="#22d3ee" strokeWidth="2" strokeDasharray="5,5" />
                   <line x1="50%" y1="50%" x2="80%" y2="25%" stroke="#22d3ee" strokeWidth="2" />
                   <line x1="50%" y1="50%" x2="75%" y2="80%" stroke="#f59e0b" strokeWidth="2" />
                   <line x1="50%" y1="50%" x2="25%" y2="75%" stroke="#6366f1" strokeWidth="2" strokeDasharray="4,4" className="animate-pulse" />
                </svg>

                {/* Satellite Nodes */}
                <div className="absolute top-[25%] left-[15%] flex flex-col items-center z-20">
                   <div className="w-10 h-10 rounded-full bg-emerald-500/20 border border-emerald-500/50 flex items-center justify-center">
                     <Globe className="w-5 h-5 text-emerald-400" />
                   </div>
                   <span className="mt-1 text-[10px] text-secondary font-mono">US-EAST</span>
                </div>

                <div className="absolute top-[20%] right-[15%] flex flex-col items-center z-20">
                   <div className="w-10 h-10 rounded-full bg-emerald-500/20 border border-emerald-500/50 flex items-center justify-center">
                     <Globe className="w-5 h-5 text-emerald-400" />
                   </div>
                   <span className="mt-1 text-[10px] text-secondary font-mono">EU-WEST</span>
                </div>

                <div className="absolute bottom-[15%] right-[20%] flex flex-col items-center z-20">
                   <div className="w-10 h-10 rounded-full bg-amber-500/20 border border-amber-500/50 flex items-center justify-center shadow-[0_0_20px_rgba(245,158,11,0.2)]">
                     <AlertTriangle className="w-5 h-5 text-amber-400" />
                   </div>
                   <span className="mt-1 text-[10px] text-secondary font-mono text-amber-200">JP-TOKYO</span>
                </div>

                <div className="absolute bottom-[20%] left-[20%] flex flex-col items-center z-20">
                   <div className="w-10 h-10 rounded-full bg-indigo-500/20 border border-indigo-500/50 flex items-center justify-center animate-pulse">
                     <Zap className="w-5 h-5 text-indigo-400" />
                   </div>
                   <span className="mt-1 text-[10px] text-secondary font-mono text-indigo-200">AP-SOUTH</span>
                </div>

              </div>
            </div>
          </div>

          {/* Node Registry List */}
          <div className="col-span-1 flex flex-col gap-4 h-full max-h-[500px] overflow-y-auto custom-scrollbar pr-2">
            {nodes.map((node, i) => (
              <motion.div 
                key={node.id}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: i * 0.1 }}
                className={`card-glass p-5 ${
                  node.status === 'degraded' ? 'border-amber-500/30 bg-amber-500/5' : 
                  node.status === 'provisioning' ? 'border-indigo-500/30' : ''
                }`}
              >
                <div className="flex justify-between items-start mb-3">
                  <div>
                    <h3 className="font-bold text-sm text-white">{node.region}</h3>
                    <p className="text-[10px] text-secondary font-mono mt-0.5">{node.id}</p>
                  </div>
                  {node.status === 'active' && <ShieldCheck className="w-4 h-4 text-emerald-400" />}
                  {node.status === 'degraded' && <ShieldAlert className="w-4 h-4 text-amber-400" />}
                  {node.status === 'provisioning' && <Activity className="w-4 h-4 text-indigo-400 animate-pulse" />}
                </div>

                <div className="grid grid-cols-2 gap-4 mt-4 pt-4 border-t border-border-faint">
                  <div>
                    <span className="block text-[10px] text-secondary uppercase mb-1">Trust Score</span>
                    <span className={`text-sm font-bold font-mono ${node.trustScore >= 0.95 ? 'text-emerald-400' : 'text-amber-400'}`}>
                      {node.trustScore}
                    </span>
                  </div>
                  <div>
                    <span className="block text-[10px] text-secondary uppercase mb-1">Load</span>
                    <span className="text-sm font-bold font-mono text-white">{node.load}%</span>
                  </div>
                </div>

                <div className="mt-4 flex gap-2">
                  {node.modalities.map(mod => (
                    <span key={mod} className="badge badge-slate text-[9px] uppercase">{mod}</span>
                  ))}
                </div>
                
                {node.status === 'degraded' && (
                  <button className="w-full mt-4 py-1.5 btn-secondary btn-secondary-dark border-amber-500/30 text-amber-400 text-xs">
                    Trigger Self-Healing
                  </button>
                )}
              </motion.div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
