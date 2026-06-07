import React from 'react';

const GUIDES = [
  { icon: '⚡', title: 'Quickstart in 5 Minutes', desc: 'Install the SDK, configure your API key, and fire your first intelligent route.', time: '5 min', tag: 'Start Here' },
  { icon: '💰', title: 'Configure Budget Guardrails', desc: 'Set hard caps, throttle thresholds, and alert webhooks to prevent runaway spend.', time: '3 min', tag: 'Critical' },
  { icon: '🔄', title: 'Understanding Smart Routing', desc: 'How the EQS engine evaluates model quality and cost to pick the optimal provider.', time: '8 min', tag: 'Core Concept' },
  { icon: '🧪', title: 'Shadow Routing & A/B Tests', desc: 'Safely validate new providers before shifting live traffic.', time: '10 min', tag: 'Advanced' },
  { icon: '🤖', title: 'Building Long-Running Agents', desc: 'Use the Workflow Engine to create checkpointed, resumable AI agents.', time: '15 min', tag: 'Advanced' },
  { icon: '📊', title: 'ROI Reporting for Stakeholders', desc: 'Export savings reports and competitor cost comparisons for executive review.', time: '4 min', tag: 'Business' },
];

export const GettingStarted: React.FC = () => (
  <div className="min-h-screen bg-slate-950 text-slate-200 p-8 font-sans">
    <div className="max-w-5xl mx-auto">
      <div className="mb-10">
        <p className="text-slate-500 text-sm font-medium uppercase tracking-widest mb-2">Documentation</p>
        <h1 className="text-4xl font-bold text-white mb-3">Getting Started</h1>
        <p className="text-slate-400 text-lg">Everything you need to get maximum value from your platform.</p>
      </div>

      {/* Quick Install */}
      <div className="bg-slate-900 border border-slate-700/60 rounded-2xl p-6 mb-8">
        <h2 className="text-lg font-bold text-white mb-4">Install the SDK</h2>
        <div className="flex gap-3">
          {['pip install orchestrator-sdk', 'npm install @orchestrator/sdk'].map(cmd => (
            <div key={cmd} className="flex-1 bg-slate-950 border border-slate-700 rounded-xl px-4 py-3 font-mono text-sm text-emerald-400 flex items-center justify-between">
              <span>{cmd}</span>
              <button className="text-slate-500 hover:text-white text-xs ml-4">Copy</button>
            </div>
          ))}
        </div>
      </div>

      {/* Guide Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {GUIDES.map(g => (
          <a key={g.title} href="#" className="group bg-slate-900 border border-slate-700/60 hover:border-blue-500/50 rounded-2xl p-5 transition-all duration-200 hover:shadow-lg hover:shadow-blue-500/5 cursor-pointer block">
            <div className="flex items-start justify-between mb-3">
              <span className="text-3xl">{g.icon}</span>
              <span className="px-2 py-0.5 rounded-full text-xs font-medium bg-slate-800 text-slate-400 border border-slate-700">{g.tag}</span>
            </div>
            <h3 className="text-white font-semibold text-sm mb-1.5 group-hover:text-blue-400 transition-colors">{g.title}</h3>
            <p className="text-slate-400 text-xs leading-relaxed mb-3">{g.desc}</p>
            <p className="text-slate-600 text-xs">📖 {g.time} read</p>
          </a>
        ))}
      </div>
    </div>
  </div>
);
