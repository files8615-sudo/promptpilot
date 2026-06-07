import React from 'react';
import { PanelCard } from '../components/layout/PanelCard';

export const RuntimeModePanel: React.FC = () => (
  <PanelCard title="Runtime Mode Selector" className="col-span-1">
    <div className="text-sm text-slate-300">Mode toggles.</div>
  </PanelCard>
);
