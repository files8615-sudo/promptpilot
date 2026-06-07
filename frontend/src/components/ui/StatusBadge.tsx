import React from 'react';

export const StatusBadge: React.FC<{ status: string }> = ({ status }) => {
  let color = 'bg-slate-700 text-slate-300';
  if (status === 'healthy' || status === 'normal') color = 'bg-emerald-500/20 text-emerald-400 border-emerald-500/50';
  if (status === 'degraded' || status === 'warning') color = 'bg-amber-500/20 text-amber-400 border-amber-500/50';
  if (status === 'outage' || status === 'hard_stopped') color = 'bg-red-500/20 text-red-400 border-red-500/50';
  
  return (
    <span className={`px-2 py-1 text-xs font-semibold rounded-full border ${color} uppercase tracking-wider`}>
      {status.replace('_', ' ')}
    </span>
  );
};
