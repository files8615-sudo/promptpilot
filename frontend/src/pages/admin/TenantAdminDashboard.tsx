import React from 'react';
import { PanelCard } from '../../components/layout/PanelCard';
import { DashboardGrid } from '../../components/layout/DashboardGrid';

export const TenantAdminDashboard: React.FC = () => {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-200 p-8 font-sans">
      <header className="mb-10 flex justify-between items-center">
        <div>
          <h1 className="text-3xl font-bold bg-clip-text text-transparent bg-gradient-to-r from-blue-400 to-emerald-400">
            Enterprise Admin Portal
          </h1>
          <p className="text-slate-400 mt-2">Manage routing rules, billing caps, and view ROI.</p>
        </div>
        <div className="px-4 py-2 bg-slate-900 border border-slate-700 rounded-full text-sm font-medium">
          Org: <span className="text-white">Acme Corp</span>
        </div>
      </header>

      <DashboardGrid>
        <PanelCard title="Live Budget Tracking" className="col-span-2 relative overflow-hidden">
          <div className="absolute inset-0 bg-gradient-to-br from-emerald-900/20 to-transparent pointer-events-none" />
          <div className="flex justify-between items-end mb-4">
            <div>
              <div className="text-4xl font-bold text-emerald-400">$12,450.00</div>
              <div className="text-sm text-slate-400 mt-1">Current MTD Spend</div>
            </div>
            <div className="text-right">
              <div className="text-xl font-medium text-slate-300">$15,000.00 Cap</div>
              <div className="text-sm text-slate-500 mt-1">83% Utilization</div>
            </div>
          </div>
          {/* Progress Bar */}
          <div className="w-full h-2 bg-slate-800 rounded-full mt-4">
            <div className="h-2 bg-emerald-500 rounded-full" style={{ width: '83%' }}></div>
          </div>
        </PanelCard>

        <PanelCard title="Premium Avoided" className="col-span-1">
          <div className="text-3xl font-bold text-blue-400">+$3,240</div>
          <p className="text-xs text-slate-400 mt-2">Saved via Smart Fallback & Semantic Cache vs native GPT-4o pricing.</p>
        </PanelCard>
        
        <PanelCard title="Active Routing Mode" className="col-span-1">
          <div className="px-4 py-2 bg-blue-900/30 border border-blue-500/50 rounded text-blue-400 font-bold inline-block mb-2">
            BALANCED
          </div>
          <p className="text-xs text-slate-400">Optimizing for cost while ensuring p95 latency stays under 4s.</p>
        </PanelCard>
      </DashboardGrid>
    </div>
  );
};
