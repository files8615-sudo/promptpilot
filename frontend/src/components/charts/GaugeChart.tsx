import React from 'react';

export const GaugeChart: React.FC<{ value: number, max: number }> = ({ value, max }) => {
  return (
    <div className="w-24 h-24 rounded-full border-4 border-emerald-500 flex items-center justify-center font-bold">
      {Math.round((value / max) * 100)}%
    </div>
  );
};
