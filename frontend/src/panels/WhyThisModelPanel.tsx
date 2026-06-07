import React from 'react';
import { PanelCard } from '../components/layout/PanelCard';

export const WhyThisModelPanel: React.FC = () => (
  <PanelCard title="Why This Model?" className="col-span-1">
    <div className="text-sm text-slate-300">Decision explanations go here.</div>
  </PanelCard>
);
