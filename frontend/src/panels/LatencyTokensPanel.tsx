import React from 'react';
import { PanelCard } from '../components/layout/PanelCard';

export const LatencyTokensPanel: React.FC = () => (
  <PanelCard title="Latency & Token Tracking" className="col-span-2">
    <div className="text-sm text-slate-300">Latency metrics.</div>
  </PanelCard>
);
