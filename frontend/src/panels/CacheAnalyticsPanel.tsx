import React from 'react';
import { PanelCard } from '../components/layout/PanelCard';

export const CacheAnalyticsPanel: React.FC = () => (
  <PanelCard title="Semantic Cache Analytics" className="col-span-1">
    <div className="text-sm text-slate-300">Cache hit rates.</div>
  </PanelCard>
);
