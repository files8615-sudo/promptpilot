import React from 'react';
import { PanelCard } from '../components/layout/PanelCard';

export const EscalationTracePanel: React.FC = () => (
  <PanelCard title="Escalation Traces" className="col-span-2">
    <div className="text-sm text-slate-300">Trace list.</div>
  </PanelCard>
);
