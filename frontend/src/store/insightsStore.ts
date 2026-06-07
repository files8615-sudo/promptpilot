import { create } from 'zustand';

interface ProviderHealth {
  status: string;
  latency_p95: number;
  error_rate: number;
}

interface InsightsState {
  providerHealth: Record<string, ProviderHealth>;
  setProviderHealth: (providerId: string, health: ProviderHealth) => void;
  
  escalations: any[];
  addEscalation: (escalation: any) => void;
  
  securityAnomalies: any[];
  addSecurityAnomaly: (anomaly: any) => void;
}

export const useInsightsStore = create<InsightsState>((set) => ({
  providerHealth: {},
  setProviderHealth: (providerId, health) => set((state) => ({
    providerHealth: {
      ...state.providerHealth,
      [providerId]: health
    }
  })),
  
  escalations: [],
  addEscalation: (escalation) => set((state) => ({
    escalations: [escalation, ...state.escalations].slice(0, 50)
  })),
  
  securityAnomalies: [],
  addSecurityAnomaly: (anomaly) => set((state) => ({
    securityAnomalies: [anomaly, ...state.securityAnomalies].slice(0, 50)
  }))
}));
