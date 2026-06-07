import React, { useEffect } from 'react';
import { billingWs } from '../../lib/wsClient';
import { useBillingStore } from '../../store/billingStore';

export const BillingDashboard: React.FC = () => {
  const { currentSpend, cap, utilizationPct, status, updateSpend, alerts, addAlert } = useBillingStore();

  useEffect(() => {
    billingWs.connect('dummy-token');
    
    billingWs.on('spend_update', (payload) => {
      updateSpend(payload.current_spend, payload.cap, payload.utilization_pct);
    });
    
    billingWs.on('budget_alert', (payload) => {
      addAlert(payload);
    });

    return () => {
      billingWs.disconnect();
    };
  }, []);

  const getStatusColor = () => {
    if (status === 'hard_stopped') return 'text-red-500';
    if (status === 'throttled') return 'text-orange-500';
    if (status === 'warning') return 'text-amber-500';
    return 'text-emerald-500';
  };

  const getProgressColor = () => {
    if (utilizationPct >= 1) return 'bg-red-500';
    if (utilizationPct >= 0.8) return 'bg-orange-500';
    if (utilizationPct >= 0.5) return 'bg-amber-500';
    return 'bg-emerald-500';
  };

  return (
    <div className="min-h-screen bg-slate-900 text-slate-100 p-8">
      <header className="mb-8 flex justify-between items-center">
        <div>
          <h1 className="text-3xl font-bold text-white mb-2">Billing & Enforcement</h1>
          <p className="text-slate-400">Live Enterprise Budget Controls</p>
        </div>
        <div>
          <button className="bg-blue-600 hover:bg-blue-700 text-white px-4 py-2 rounded font-medium transition-colors">
            Manage Limits
          </button>
        </div>
      </header>
      
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        
        {/* Main Budget Card */}
        <div className="bg-slate-800 rounded-xl p-6 border border-slate-700 col-span-2">
          <div className="flex justify-between items-start mb-6">
            <h2 className="text-xl font-semibold text-white">Current Billing Cycle</h2>
            <div className={`px-3 py-1 rounded-full text-xs font-bold uppercase tracking-wide bg-slate-900 border ${getStatusColor()} border-current`}>
              {status.replace('_', ' ')}
            </div>
          </div>
          
          <div className="mb-8">
            <div className="flex justify-between items-end mb-2">
              <div>
                <span className="text-4xl font-bold">${currentSpend.toFixed(2)}</span>
                <span className="text-slate-400 ml-2">/ ${cap.toFixed(2)}</span>
              </div>
              <div className="text-xl font-medium">
                {(utilizationPct * 100).toFixed(1)}%
              </div>
            </div>
            
            {/* Progress Bar */}
            <div className="w-full h-4 bg-slate-700 rounded-full overflow-hidden">
              <div 
                className={`h-full ${getProgressColor()} transition-all duration-500 ease-out`}
                style={{ width: `${Math.min(utilizationPct * 100, 100)}%` }}
              />
            </div>
            
            <div className="flex justify-between text-xs text-slate-500 mt-2">
              <span>$0</span>
              <span>Warning: 50%</span>
              <span>Throttle: 80%</span>
              <span>Stop: 100%</span>
            </div>
          </div>
          
          <div className="grid grid-cols-3 gap-4">
            <div className="bg-slate-900 p-4 rounded-lg">
              <div className="text-sm text-slate-400 mb-1">Forecast Spend</div>
              <div className="text-lg font-semibold">${(cap * 0.85).toFixed(2)}</div>
            </div>
            <div className="bg-slate-900 p-4 rounded-lg">
              <div className="text-sm text-slate-400 mb-1">Prepaid Credits</div>
              <div className="text-lg font-semibold">$0.00</div>
            </div>
            <div className="bg-slate-900 p-4 rounded-lg">
              <div className="text-sm text-slate-400 mb-1">Days Until Cap</div>
              <div className="text-lg font-semibold text-emerald-400">Safe</div>
            </div>
          </div>
        </div>

        {/* Alerts Feed */}
        <div className="bg-slate-800 rounded-xl p-6 border border-slate-700 h-full flex flex-col">
          <h2 className="text-xl font-semibold mb-4 text-white">Live Alerts Feed</h2>
          
          <div className="flex-grow overflow-y-auto space-y-3">
            {alerts.length === 0 ? (
              <div className="h-full flex items-center justify-center text-slate-500 italic">
                No budget alerts this cycle.
              </div>
            ) : (
              alerts.map((alert, i) => (
                <div key={i} className="bg-slate-900 p-3 rounded-lg border-l-4 border-amber-500">
                  <div className="flex justify-between text-sm mb-1">
                    <span className="font-medium text-amber-500">Threshold Crossed</span>
                    <span className="text-slate-500">Just now</span>
                  </div>
                  <p className="text-sm text-slate-300">
                    Spend reached ${(alert.current_spend).toFixed(2)} ({(alert.threshold_pct * 100)}% of cap).
                  </p>
                </div>
              ))
            )}
          </div>
        </div>
        
      </div>
    </div>
  );
};
