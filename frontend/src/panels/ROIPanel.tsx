import React, { useEffect, useState } from 'react';
import { PanelCard } from '../components/layout/PanelCard';

interface ROIData {
  total_spend_usd: number;
  estimated_competitor_cost_usd: number;
  savings_usd: number;
}

export const ROIPanel: React.FC<{ orgId: string }> = ({ orgId }) => {
  const [data, setData] = useState<ROIData | null>(null);

  useEffect(() => {
    // In real app, fetch from /api/v1/insights/roi
    // Mocking fetch
    setTimeout(() => {
      setData({
        total_spend_usd: 1245.50,
        estimated_competitor_cost_usd: 1557.50,
        savings_usd: 312.00
      });
    }, 500);
  }, [orgId]);

  if (!data) return <PanelCard title="Monthly ROI & Savings" className="col-span-2">Loading...</PanelCard>;

  return (
    <PanelCard title="Monthly ROI & Savings" headerColor="text-emerald-400" className="col-span-2">
      <div className="grid grid-cols-2 gap-4">
        <div className="bg-slate-900 p-4 rounded-lg">
          <div className="text-sm text-slate-400">Platform Spend</div>
          <div className="text-2xl font-bold">${data.total_spend_usd.toFixed(2)}</div>
        </div>
        <div className="bg-slate-900 p-4 rounded-lg border border-emerald-500/30">
          <div className="text-sm text-slate-400">Estimated Savings</div>
          <div className="text-2xl font-bold text-emerald-400">+${data.savings_usd.toFixed(2)}</div>
        </div>
      </div>
    </PanelCard>
  );
};
