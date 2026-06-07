import React, { useEffect } from 'react';
import { insightsWs } from '../../lib/wsClient';
import { useInsightsStore } from '../../store/insightsStore';

export const InsightsDashboard: React.FC = () => {
  const { providerHealth, setProviderHealth, escalations, addEscalation, securityAnomalies, addSecurityAnomaly } = useInsightsStore();

  useEffect(() => {
    // Connect to websocket
    insightsWs.connect('dummy-token'); // Replace with actual token from auth
    
    // Set up listeners
    insightsWs.on('provider_health_update', (payload) => {
      setProviderHealth(payload.provider_id, payload);
    });
    
    insightsWs.on('escalation_event', (payload) => {
      addEscalation(payload);
    });
    
    insightsWs.on('security_anomaly', (payload) => {
      addSecurityAnomaly(payload);
    });

    return () => {
      insightsWs.disconnect();
    };
  }, []);

  return (
    <div className="min-h-screen bg-slate-900 text-slate-100 p-8">
      <header className="mb-8">
        <h1 className="text-3xl font-bold text-white mb-2">Runtime Insights</h1>
        <p className="text-slate-400">Live AI Orchestration Intelligence</p>
      </header>
      
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-6">
        
        {/* Panel 1: ROI & Savings */}
        <div className="bg-slate-800 rounded-xl p-6 border border-slate-700 col-span-2">
          <h2 className="text-xl font-semibold mb-4 text-emerald-400">Monthly ROI & Savings</h2>
          <div className="grid grid-cols-2 gap-4">
            <div className="bg-slate-900 p-4 rounded-lg">
              <div className="text-sm text-slate-400">Platform Spend</div>
              <div className="text-2xl font-bold">$1,245.50</div>
            </div>
            <div className="bg-slate-900 p-4 rounded-lg border border-emerald-500/30">
              <div className="text-sm text-slate-400">Estimated Savings</div>
              <div className="text-2xl font-bold text-emerald-400">+$312.00</div>
            </div>
          </div>
        </div>

        {/* Panel 2: Provider Health */}
        <div className="bg-slate-800 rounded-xl p-6 border border-slate-700 col-span-2">
          <h2 className="text-xl font-semibold mb-4 text-blue-400">Provider Health Matrix</h2>
          <div className="space-y-3">
            {Object.keys(providerHealth).length === 0 ? (
              <p className="text-slate-500 italic">Waiting for provider telemetry...</p>
            ) : (
              Object.entries(providerHealth).map(([provider, health]) => (
                <div key={provider} className="flex justify-between items-center bg-slate-900 p-3 rounded-lg">
                  <span className="font-medium capitalize">{provider}</span>
                  <div className="flex gap-4 text-sm">
                    <span className={health.status === 'healthy' ? 'text-emerald-400' : 'text-red-400'}>
                      {health.status}
                    </span>
                    <span className="text-slate-400">{health.latency_p95}ms p95</span>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
        
        {/* Panel 3: Cache Analytics */}
        <div className="bg-slate-800 rounded-xl p-6 border border-slate-700">
          <h2 className="text-xl font-semibold mb-4 text-purple-400">Semantic Cache</h2>
          <div className="flex flex-col gap-2">
            <div className="text-4xl font-bold">24.5%</div>
            <div className="text-sm text-slate-400">Hit Rate (Last 7 Days)</div>
          </div>
        </div>
        
        {/* Panel 4: Escalation Traces */}
        <div className="bg-slate-800 rounded-xl p-6 border border-slate-700 col-span-2">
          <h2 className="text-xl font-semibold mb-4 text-amber-400">Premium Escalations Avoided</h2>
          <div className="space-y-2">
            {escalations.length === 0 ? (
              <p className="text-slate-500 italic">No recent escalations.</p>
            ) : (
              escalations.slice(0, 3).map((esc, i) => (
                <div key={i} className="text-sm bg-slate-900 p-2 rounded border-l-2 border-amber-500">
                  <span className="text-slate-400">{new Date(esc.timestamp).toLocaleTimeString()}</span> - 
                  Routed to {esc.escalated_to} ({esc.reason})
                </div>
              ))
            )}
          </div>
        </div>
        
        {/* More panels would go here according to the 10-panel P13 design */}
        <div className="bg-slate-800 rounded-xl p-6 border border-slate-700 col-span-1 border-dashed flex items-center justify-center text-slate-500">
          Security Anomalies Panel
        </div>
        
        <div className="bg-slate-800 rounded-xl p-6 border border-slate-700 col-span-1 border-dashed flex items-center justify-center text-slate-500">
          Org Usage Trends Panel
        </div>
        
      </div>
    </div>
  );
};
