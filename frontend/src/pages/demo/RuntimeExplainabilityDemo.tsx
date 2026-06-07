import React, { useState, useEffect } from 'react';

export const RuntimeExplainabilityDemo: React.FC = () => {
  const [step, setStep] = useState(0);

  useEffect(() => {
    const timer = setInterval(() => {
      setStep((prev) => (prev < 4 ? prev + 1 : 0));
    }, 3000);
    return () => clearInterval(timer);
  }, []);

  return (
    <div className="min-h-screen bg-slate-950 p-10 flex flex-col items-center justify-center font-sans">
      <div className="text-center mb-12">
        <h1 className="text-4xl font-bold text-white tracking-tight">How We Route</h1>
        <p className="text-slate-400 mt-4 max-w-2xl">
          Watch the routing engine evaluate EQS scores, handle an unexpected provider failure, and execute a sub-millisecond failover invisibly to the end-user.
        </p>
      </div>

      <div className="w-full max-w-4xl bg-slate-900 rounded-xl border border-slate-700 shadow-2xl overflow-hidden flex flex-col">
        {/* Stages visualization */}
        <div className="flex bg-slate-800 p-4 border-b border-slate-700 font-medium text-sm">
          <div className={`flex-1 text-center ${step >= 0 ? 'text-blue-400' : 'text-slate-500'}`}>1. Intent Scored</div>
          <div className={`flex-1 text-center ${step >= 1 ? 'text-blue-400' : 'text-slate-500'}`}>2. Provider Selected</div>
          <div className={`flex-1 text-center ${step >= 2 ? 'text-amber-400' : 'text-slate-500'}`}>3. Outage Detected</div>
          <div className={`flex-1 text-center ${step >= 3 ? 'text-emerald-400' : 'text-slate-500'}`}>4. Safe Fallback</div>
        </div>

        <div className="p-12 h-64 flex items-center justify-center">
          {step === 0 && <div className="text-2xl text-slate-300 animate-pulse">Evaluating Prompt Complexity... (EQS: 0.82)</div>}
          {step === 1 && <div className="text-2xl text-blue-400 font-bold">Selected: OpenAI GPT-4o (Cost: $0.015/1k)</div>}
          {step === 2 && (
            <div className="text-center">
              <div className="text-2xl text-red-400 font-bold mb-2">⚠ OpenAI 503 Service Unavailable</div>
              <div className="text-sm text-slate-400">Circuit Breaker Tripped. Isolating provider...</div>
            </div>
          )}
          {step === 3 && (
            <div className="text-center">
              <div className="text-2xl text-emerald-400 font-bold mb-2">Fallback: Anthropic Claude 3.5 Sonnet</div>
              <div className="text-sm text-slate-400">Seamless failover executed in 12ms. User unaffected.</div>
            </div>
          )}
          {step === 4 && <div className="text-2xl text-emerald-500 font-bold">Request Completed Successfully</div>}
        </div>
      </div>
    </div>
  );
};
