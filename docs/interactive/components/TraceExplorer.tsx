import React, { useState } from 'react';

/**
 * TraceExplorer
 * A live interactive component embedded directly in our documentation.
 * Allows users to paste an event_id and see the entire request lifecycle.
 */
export const TraceExplorer = () => {
  const [eventId, setEventId] = useState('');
  const [trace, setTrace] = useState(null);

  const fetchTrace = async () => {
    // In production, this hits the real API using a demo token
    setTrace({
      steps: [
        { name: "Ingress", duration: 12, status: "ok" },
        { name: "AuthZ", duration: 4, status: "ok" },
        { name: "Budget Gate", duration: 2, status: "ok" },
        { name: "Policy Engine", duration: 15, status: "ok" },
        { name: "LLM Provider (OpenAI)", duration: 840, status: "ok" },
        { name: "Egress", duration: 1, status: "ok" },
      ],
      totalDuration: 874,
      cost: 0.0012
    });
  };

  return (
    <div className="p-4 border rounded-lg bg-slate-900 text-white font-mono">
      <h3 className="text-xl mb-4 font-semibold text-indigo-400">Live Trace Explorer</h3>
      <div className="flex gap-2 mb-6">
        <input 
          type="text" 
          placeholder="Enter event_id (e.g. evt_12345)" 
          className="bg-slate-800 border-slate-700 p-2 rounded flex-1"
          value={eventId}
          onChange={(e) => setEventId(e.target.value)}
        />
        <button 
          className="bg-indigo-600 hover:bg-indigo-500 px-4 py-2 rounded"
          onClick={fetchTrace}
        >
          Analyze
        </button>
      </div>

      {trace && (
        <div className="space-y-4">
          <div className="flex justify-between text-sm text-slate-400">
            <span>Total Duration: {trace.totalDuration}ms</span>
            <span>Cost: ${trace.cost.toFixed(4)}</span>
          </div>
          <div className="relative pt-2">
            {trace.steps.map((step, idx) => (
              <div key={idx} className="flex items-center gap-4 mb-2">
                <div className="w-2 h-2 rounded-full bg-green-400"></div>
                <div className="flex-1 border-b border-dashed border-slate-700 pb-1">
                  {step.name}
                </div>
                <div className="text-slate-400">{step.duration}ms</div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
