import React from 'react';

export const EscalationHeatmap: React.FC = () => {
  return (
    <div className="bg-slate-900 rounded-lg p-6 border border-slate-700">
      <h3 className="text-xl font-bold mb-4 text-white">Escalation Heatmap</h3>
      <div className="h-64 flex items-center justify-center text-slate-500 border border-slate-800 border-dashed rounded">
        [Tenant x Provider Escalation Matrix Canvas]
      </div>
    </div>
  );
};
