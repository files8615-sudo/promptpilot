import React, { useState } from 'react';

interface Props { formData: Record<string, any>; onBack: () => void; }

export const FirstRouteStep: React.FC<Props> = ({ formData, onBack }) => {
  const [prompt, setPrompt] = useState('Summarize the key benefits of enterprise AI routing.');
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<any>(null);

  const runRoute = async () => {
    setRunning(true);
    setResult(null);
    await new Promise(r => setTimeout(r, 2000));
    setResult({
      provider: 'Groq Llama 3.3 70B',
      latency: 420,
      tokens: 312,
      cost: '$0.0003',
      eqs_score: 0.91,
      cache_hit: false,
      routing_mode: 'BALANCED'
    });
    setRunning(false);
  };

  return (
    <div>
      <h2 className="text-2xl font-bold text-white mb-1">Fire Your First Route</h2>
      <p className="text-slate-400 mb-8">
        Test the routing engine live. Your org <strong className="text-white">{formData.orgName || 'workspace'}</strong> is ready.
      </p>

      <div className="space-y-4">
        <div>
          <label className="block text-sm font-medium text-slate-300 mb-2">Test Prompt</label>
          <textarea
            value={prompt}
            onChange={e => setPrompt(e.target.value)}
            rows={3}
            className="w-full px-4 py-3 bg-slate-800 border border-slate-700 rounded-xl text-white placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500 transition resize-none"
          />
        </div>

        <button
          onClick={runRoute}
          disabled={running}
          className="w-full py-3.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white font-semibold rounded-xl transition hover:shadow-lg hover:shadow-emerald-500/20 flex items-center justify-center gap-2"
        >
          {running ? (
            <><span className="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" />Routing intelligently...</>
          ) : '⚡ Route Now'}
        </button>

        {result && (
          <div className="bg-slate-800/60 border border-emerald-500/30 rounded-xl p-5 space-y-3 animate-in fade-in">
            <p className="text-emerald-400 font-semibold text-sm">✓ Route Successful</p>
            <div className="grid grid-cols-3 gap-3 text-center">
              {[
                { label: 'Provider', value: result.provider, color: 'text-white' },
                { label: 'Latency', value: `${result.latency}ms`, color: 'text-blue-400' },
                { label: 'Cost', value: result.cost, color: 'text-emerald-400' },
                { label: 'EQS Score', value: result.eqs_score, color: 'text-purple-400' },
                { label: 'Tokens', value: result.tokens, color: 'text-white' },
                { label: 'Mode', value: result.routing_mode, color: 'text-amber-400' },
              ].map(m => (
                <div key={m.label} className="bg-slate-900/60 rounded-lg p-2.5">
                  <p className={`text-sm font-bold ${m.color}`}>{m.value}</p>
                  <p className="text-xs text-slate-500 mt-0.5">{m.label}</p>
                </div>
              ))}
            </div>
            <a href="/dashboard" className="block w-full mt-2 py-3 bg-blue-600 hover:bg-blue-500 text-white font-semibold rounded-xl transition text-center">
              Go to Dashboard →
            </a>
          </div>
        )}
      </div>

      {!result && (
        <button onClick={onBack} className="w-full mt-4 py-3 bg-slate-800 hover:bg-slate-700 text-slate-400 rounded-xl transition text-sm">
          ← Back
        </button>
      )}
    </div>
  );
};
