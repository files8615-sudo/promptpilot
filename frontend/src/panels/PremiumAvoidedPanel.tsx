import React from 'react';
import { PanelCard } from '../components/layout/PanelCard';

export const PremiumAvoidedPanel: React.FC = () => (
  <PanelCard title="Premium Avoided" className="col-span-1">
    <div className="text-sm text-slate-300">Avoided premium cost.</div>
  </PanelCard>
);
