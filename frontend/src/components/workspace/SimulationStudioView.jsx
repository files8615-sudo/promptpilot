import React, { useState } from 'react';
import { Play, Box, Layers, History, Settings2, BarChart2 } from 'lucide-react';
import { motion, AnimatePresence } from 'framer-motion';

export default function SimulationStudioView() {
  const [status, setStatus] = useState('idle'); // idle, running, completed
  const [results, setResults] = useState(null);

  const runSimulation = () => {
    setStatus('running');
    setTimeout(() => {
      setStatus('completed');
      setResults({
        cost_delta_pct: -15.4,
        latency_delta_ms: +45,
        total_requests_simulated: 10450,
        errors_caught: 12
      });
    }, 2500);
  };

  return (
    <div className="min-h-screen bg-app-dark text-white p-8 relative overflow-hidden">
      <div className="absolute inset-0 noise-overlay pointer-events-none" />
      <div className="absolute inset-0 grid-pattern pointer-events-none opacity-40" />

      <div className="max-w-7xl mx-auto relative z-10 animate-fade-in">
        <header className="mb-10 flex flex-col gap-2">
          <h1 className="text-heading text-gradient">Digital Twin Simulation Studio</h1>
          <p className="text-secondary text-sm">Safely test routing policies against historical traffic shadows before deploying to production.</p>
        </header>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
          
          {/* Configuration Panel */}
          <div className="col-span-1 flex flex-col gap-6">
            <div className="card-glass p-6">
              <div className="flex items-center gap-2 mb-6">
                <Settings2 className="w-5 h-5 text-indigo-400" />
                <h2 className="text-lg font-bold">Policy Configuration</h2>
              </div>
              
              <div className="flex flex-col gap-4">
                <div>
                  <label className="text-xs text-secondary font-bold uppercase mb-2 block">Primary Target</label>
                  <select className="input-base input-dark w-full appearance-none">
                    <option>groq-llama-3.3-70b</option>
                    <option>gemini-2.5-flash</option>
                    <option>claude-haiku-3-5</option>
                    <option>gpt-5-mini</option>
                    <option>claude-sonnet-4</option>
                  </select>
                </div>
                <div>
                  <label className="text-xs text-secondary font-bold uppercase mb-2 block">Fallback Target</label>
                  <select className="input-base input-dark w-full appearance-none">
                    <option>gemini-2.5-pro</option>
                    <option>claude-sonnet-4</option>
                    <option>gpt-5</option>
                  </select>
                </div>
                <div>
                  <label className="text-xs text-secondary font-bold uppercase mb-2 block">Traffic Shadow Window</label>
                  <select className="input-base input-dark w-full appearance-none">
                    <option>Last 24 Hours</option>
                    <option>Last 7 Days</option>
                    <option>Peak Load Incident (Dec 14)</option>
                  </select>
                </div>
              </div>

              <div className="mt-8">
                <button 
                  onClick={runSimulation}
                  disabled={status === 'running'}
                  className="btn-primary w-full justify-center py-3"
                >
                  {status === 'running' ? (
                    <span className="flex items-center gap-2"><div className="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" /> Simulating...</span>
                  ) : (
                    <span className="flex items-center gap-2"><Play className="w-4 h-4" /> Run Shadow Simulation</span>
                  )}
                </button>
              </div>
            </div>
          </div>

          {/* Visualization & Results Panel */}
          <div className="col-span-1 lg:col-span-2">
            <div className="card-glass p-6 h-full flex flex-col min-h-[500px]">
              <div className="flex items-center gap-2 mb-6">
                <Box className="w-5 h-5 text-emerald-400" />
                <h2 className="text-lg font-bold">Simulation Results</h2>
              </div>

              <AnimatePresence mode="wait">
                {status === 'idle' && (
                  <motion.div 
                    key="idle"
                    initial={{ opacity: 0, scale: 0.95 }}
                    animate={{ opacity: 1, scale: 1 }}
                    exit={{ opacity: 0, y: -20 }}
                    transition={{ duration: 0.3 }}
                    className="flex-1 flex flex-col items-center justify-center text-center opacity-50"
                  >
                    <Layers className="w-16 h-16 mb-4 text-secondary" />
                    <h3 className="text-lg font-bold mb-2">Ready to Simulate</h3>
                    <p className="text-sm text-secondary max-w-sm">Configure your policy changes and run the simulation to see the projected impact on cost and latency.</p>
                  </motion.div>
                )}

                {status === 'running' && (
                  <motion.div 
                    key="running"
                    initial={{ opacity: 0, scale: 0.95 }}
                    animate={{ opacity: 1, scale: 1 }}
                    exit={{ opacity: 0, y: -20 }}
                    transition={{ duration: 0.3 }}
                    className="flex-1 flex flex-col items-center justify-center"
                  >
                    <div className="relative">
                      <div className="w-24 h-24 border-4 border-indigo-500/20 rounded-full flex items-center justify-center relative overflow-hidden">
                        <motion.div 
                          animate={{ rotate: 360 }}
                          transition={{ repeat: Infinity, duration: 2, ease: "linear" }}
                          className="absolute inset-0 border-4 border-indigo-500 rounded-full border-t-transparent border-r-transparent" 
                        />
                        <History className="w-8 h-8 text-indigo-400 relative z-10" />
                      </div>
                    </div>
                    <h3 className="text-lg font-bold mt-6 text-indigo-400">Replaying Traffic...</h3>
                    <p className="text-sm text-secondary mt-2">Injecting historical payloads into the digital twin.</p>
                  </motion.div>
                )}

                {status === 'completed' && results && (
                  <motion.div 
                    key="completed"
                    initial={{ opacity: 0, scale: 0.95, y: 20 }}
                    animate={{ opacity: 1, scale: 1, y: 0 }}
                    transition={{ duration: 0.5, type: "spring", stiffness: 300, damping: 24 }}
                    className="flex-1"
                  >
                    <div className="grid grid-cols-2 gap-4 mb-8">
                      <div className="bg-bg-subtle border border-border-faint rounded-xl p-6 shadow-[0_0_20px_rgba(16,185,129,0.05)]">
                        <div className="text-sm text-secondary mb-2">Projected Cost Delta</div>
                        <div className="text-4xl font-bold text-emerald-400 text-num mb-1">{results.cost_delta_pct}%</div>
                        <div className="text-xs text-secondary">Estimated savings vs production</div>
                      </div>
                      <div className="bg-bg-subtle border border-border-faint rounded-xl p-6 shadow-[0_0_20px_rgba(245,158,11,0.05)]">
                        <div className="text-sm text-secondary mb-2">Projected Latency Delta</div>
                        <div className="text-4xl font-bold text-amber-400 text-num mb-1">+{results.latency_delta_ms}ms</div>
                        <div className="text-xs text-secondary">Slight degradation expected</div>
                      </div>
                    </div>

                    <div className="flex items-center gap-4 bg-indigo-500/10 border border-indigo-500/20 p-4 rounded-lg relative overflow-hidden group">
                      <div className="absolute inset-0 bg-indigo-500/5 group-hover:bg-indigo-500/10 transition-colors" />
                      <BarChart2 className="w-6 h-6 text-indigo-400 shrink-0 relative z-10" />
                      <div className="relative z-10">
                        <h4 className="font-bold text-sm text-indigo-100">Simulation Complete</h4>
                        <p className="text-xs text-indigo-200/80 mt-1">Successfully replayed {results.total_requests_simulated.toLocaleString()} requests. {results.errors_caught} errors were caught safely in the sandbox.</p>
                      </div>
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>

            </div>
          </div>

        </div>
      </div>
    </div>
  );
}
