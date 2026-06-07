import React from 'react';
import { PanelCard } from '../components/layout/PanelCard';

export const OrgUsagePanel: React.FC = () => (
  <PanelCard title="Org Usage Trends" className="col-span-2">
    <div className="text-sm text-slate-300">Usage charts.</div>
  </PanelCard>
);
