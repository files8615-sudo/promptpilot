import React from 'react';
import { PanelCard } from '../components/layout/PanelCard';

export const ProviderHealthPanel: React.FC = () => (
  <PanelCard title="Provider Health Matrix" className="col-span-2">
    <div className="text-sm text-slate-300">Health grid.</div>
  </PanelCard>
);
