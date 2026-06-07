import React from 'react';

export const PanelCard: React.FC<{
  title: string;
  children: React.ReactNode;
  className?: string;
  headerColor?: string;
}> = ({ title, children, className = "", headerColor = "text-white" }) => {
  return (
    <div className={`bg-slate-800 rounded-xl p-6 border border-slate-700 flex flex-col ${className}`}>
      <h2 className={`text-xl font-semibold mb-4 ${headerColor}`}>{title}</h2>
      <div className="flex-grow">
        {children}
      </div>
    </div>
  );
};
