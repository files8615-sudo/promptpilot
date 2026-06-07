import React from 'react';
import { PanelCard } from '../components/layout/PanelCard';

export const SecurityAnomaliesPanel: React.FC = () => (
  <PanelCard title="Security Anomalies" className="col-span-1">
    <div className="text-sm text-slate-300">Anomalies feed.</div>
  </PanelCard>
);
