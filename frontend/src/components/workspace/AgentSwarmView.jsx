import React, { useState, useEffect } from 'react';
import { Network, Activity, Cpu, CheckCircle2, CircleDashed, ArrowRight, Zap, RefreshCw, XCircle } from 'lucide-react';
import { motion, AnimatePresence } from 'framer-motion';
import { API_BASE_URL } from '../../config';
import { useAuth } from '../../contexts/AuthContext';

export default function AgentSwarmView() {
  const [activeWorkflow, setActiveWorkflow] = useState(null);
  const [nodes, setNodes] = useState([]);
  const { getAuthHeaders } = useAuth();
  const [error, setError] = useState(null);

  const startSwarm = async () => {
    try {
      setActiveWorkflow({ id: "swarm-req-real", name: "Enterprise Data Synthesizer DAG" });
      setNodes([
        { id: 'n1', name: 'Query Planner Agent', status: 'running', time: '...', icon: <Cpu className="w-4 h-4 text-indigo-400 animate-pulse"/> },
        { id: 'n2', name: 'Knowledge Graph Researcher', status: 'pending', time: '-', icon: <CircleDashed className="w-4 h-4 text-slate-500"/> },
        { id: 'n3', name: 'Web Scraper Agent', status: 'pending', time: '-', icon: <CircleDashed className="w-4 h-4 text-slate-500"/> }
      ]);
      
      // 1. Decoupled Start
      const res = await fetch(`${API_BASE_URL}/v3-autonomy/swarm/execute`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...getAuthHeaders()
        },
        body: JSON.stringify({
          workflow_definition: { type: "data_synthesis" },
          initial_payload: { query: "enterprise metrics" }
        })
      });

      if (!res.ok) throw new Error('Failed to queue swarm');
      const { execution_id } = await res.json();

      // 2. Consume Stream
      let lastEventId = null;
      let headers = getAuthHeaders();
      
      const connectStream = async () => {
        if (lastEventId) headers['Last-Event-ID'] = lastEventId;
        const streamRes = await fetch(`${API_BASE_URL}/v3-autonomy/swarm/stream/${execution_id}`, { headers });
        const reader = streamRes.body.getReader();
        const decoder = new TextDecoder();
        
        // eslint-disable-next-line no-constant-condition
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          
          const chunk = decoder.decode(value);
          const lines = chunk.split('\n');
          for (let i = 0; i < lines.length; i++) {
            if (lines[i].startsWith('id: ')) {
               lastEventId = lines[i].replace('id: ', '').trim();
            }
            if (lines[i].startsWith('data: ')) {
              const dataStr = lines[i].replace('data: ', '');
              if (dataStr.trim() === '') continue;
              try {
                const data = JSON.parse(dataStr);
                // Schema V3 V3 Payload handling
                if (data.status === 'stream_closed') {
                  setNodes(prev => prev.map(n => ({ ...n, status: 'completed', icon: <CheckCircle2 className="w-4 h-4 text-emerald-400"/> })));
                } else if (data.node_id) {
                  setNodes(prev => prev.map(n => {
                    if (n.id === data.node_id) {
                      return { 
                        ...n, 
                        status: data.status, 
                        icon: data.status === 'completed' ? <CheckCircle2 className="w-4 h-4 text-emerald-400"/> : <Cpu className="w-4 h-4 text-indigo-400 animate-pulse"/>,
                        explain: data.explainability 
                      };
                    }
                    return n;
                  }));
                }
              } catch(e) {
                // ignore invalid json
              }
            }
          }
        }
      };
      
      await connectStream();

    } catch (err) {
      setError(err.message);
    }
  };

  useEffect(() => {
    startSwarm();
  }, []);

  return (
    <div className="min-h-screen bg-app-dark text-white p-8 relative overflow-hidden">
      <div className="absolute inset-0 noise-overlay pointer-events-none" />
      <div className="absolute inset-0 grid-pattern pointer-events-none opacity-40" />

      <div className="max-w-7xl mx-auto relative z-10 animate-fade-in">
        <header className="mb-10 flex flex-col gap-2">
          <div className="flex items-center gap-3">
            <Network className="w-8 h-8 text-indigo-400" />
            <h1 className="text-heading text-gradient-indigo">Agentic Swarm Orchestration</h1>
          </div>
          <p className="text-secondary text-sm">Real-time DAG visualization of multi-agent workflows and swarm economics.</p>
        </header>

        <div className="grid grid-cols-1 lg:grid-cols-4 gap-6 h-[65vh]">
          {/* Swarm Visualizer */}
          <div className="col-span-1 lg:col-span-3 card-glass flex flex-col overflow-hidden relative p-8">
            <div className="absolute top-0 inset-x-0 h-1 bg-gradient-to-r from-indigo-500 via-purple-500 to-emerald-500" />
            
            {!activeWorkflow ? (
              <div className="flex-1 flex flex-col items-center justify-center text-slate-500">
                <RefreshCw className="w-12 h-12 mb-4 animate-spin-slow opacity-50" />
                <p>Waiting for swarm execution...</p>
              </div>
            ) : (
              <div className="flex-1 flex flex-col relative">
                <div className="flex justify-between items-center mb-12">
                  <div>
                    <h2 className="text-lg font-bold text-white flex items-center gap-2">
                      <Zap className="w-5 h-5 text-amber-400" />
                      {activeWorkflow.name}
                    </h2>
                    <p className="text-xs text-secondary font-mono mt-1">Trace ID: {activeWorkflow.id}</p>
                  </div>
                  <div className="flex gap-4">
                    <div className="text-right">
                      <div className="text-[10px] text-secondary uppercase tracking-wider">Dynamic Budget</div>
                      <div className="text-lg font-bold text-white font-mono">$0.045 / $0.100</div>
                    </div>
                  </div>
                </div>

                {/* Simplified DAG UI for demo purposes */}
                <div className="flex-1 flex flex-col justify-center max-w-2xl mx-auto w-full gap-8 relative">
                  
                  {/* Edges (visual only) */}
                  <div className="absolute inset-0 pointer-events-none flex flex-col justify-center gap-8">
                    <div className="w-full h-0.5 bg-slate-800/50 relative top-[20px] -z-10" />
                    <div className="w-full h-0.5 bg-slate-800/50 relative top-[20px] -z-10" />
                    <div className="w-full h-0.5 bg-slate-800/50 relative top-[20px] -z-10" />
                  </div>

                  {nodes.map((node, i) => (
                    <motion.div 
                      key={node.id}
                      initial={{ opacity: 0, x: -20 }}
                      animate={{ opacity: 1, x: 0 }}
                      transition={{ delay: i * 0.2 }}
                      className="flex items-center gap-4 relative z-10"
                    >
                      <div className={`w-10 h-10 rounded-xl flex items-center justify-center border shadow-lg ${
                        node.status === 'completed' ? 'bg-emerald-500/10 border-emerald-500/30' :
                        node.status === 'running' ? 'bg-indigo-500/20 border-indigo-500/50 shadow-[0_0_15px_rgba(99,102,241,0.3)]' :
                        'bg-bg-subtle border-border-faint'
                      }`}>
                        {node.icon}
                      </div>
                      
                      <div className="flex-1 bg-bg-base border border-border-strong rounded-lg p-3 flex justify-between items-center group relative">
                        <div className="flex flex-col">
                          <span className={`text-sm font-bold ${node.status === 'running' ? 'text-indigo-100' : 'text-slate-300'}`}>{node.name}</span>
                          <span className="text-[10px] text-secondary font-mono capitalize">{node.status}</span>
                        </div>
                        <span className="text-xs font-mono text-slate-400 bg-app-dark px-2 py-1 rounded">{node.time}</span>
                        
                        {/* Live Explainability Overlay */}
                        {node.explain && (
                          <div className="absolute top-full left-0 mt-2 w-full bg-indigo-500/10 border border-indigo-500/30 rounded p-2 text-xs text-indigo-200 shadow-xl opacity-0 group-hover:opacity-100 transition-opacity z-50 backdrop-blur-md">
                            <div className="flex justify-between">
                              <span>Routing Confidence:</span>
                              <span className="font-mono text-emerald-400">{(node.explain.routing_confidence * 100).toFixed(1)}%</span>
                            </div>
                            <div className="flex justify-between mt-1">
                              <span>Cache Hit:</span>
                              <span className="font-mono">{node.explain.cache_hit ? 'YES' : 'NO'}</span>
                            </div>
                          </div>
                        )}
                      </div>
                    </motion.div>
                  ))}

                </div>
              </div>
            )}
          </div>

          {/* Sidebar */}
          <div className="col-span-1 flex flex-col gap-4">
            <div className="card-glass p-6">
              <h3 className="font-bold text-sm mb-4 border-b border-border-faint pb-2">Active Swarms</h3>
              <div className="flex flex-col gap-3">
                <div className="bg-indigo-500/10 border border-indigo-500/20 p-3 rounded-lg flex items-center justify-between cursor-pointer">
                  <div className="flex items-center gap-2">
                    <div className="w-2 h-2 rounded-full bg-indigo-400 animate-pulse" />
                    <span className="text-xs font-mono text-indigo-100">swarm-req-8891</span>
                  </div>
                  <ArrowRight className="w-3 h-3 text-indigo-400" />
                </div>
                <div className="bg-bg-subtle border border-border-faint p-3 rounded-lg flex items-center justify-between cursor-pointer opacity-50">
                  <div className="flex items-center gap-2">
                    <div className="w-2 h-2 rounded-full bg-emerald-400" />
                    <span className="text-xs font-mono">swarm-req-8889</span>
                  </div>
                </div>
              </div>
            </div>

            <div className="card-glass p-6 flex-1">
               <h3 className="font-bold text-sm mb-4 border-b border-border-faint pb-2">Swarm Telemetry</h3>
               <div className="space-y-4">
                 <div>
                   <div className="text-[10px] text-secondary uppercase tracking-wider mb-1">Total Agents Deployed</div>
                   <div className="text-xl font-bold font-mono text-white">124</div>
                 </div>
                 <div>
                   <div className="text-[10px] text-secondary uppercase tracking-wider mb-1">Average DAG Latency</div>
                   <div className="text-xl font-bold font-mono text-white">4.2s</div>
                 </div>
               </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
