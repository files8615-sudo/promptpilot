import { create } from 'zustand';

interface BillingState {
  currentSpend: number;
  cap: number;
  utilizationPct: number;
  status: string;
  updateSpend: (spend: number, cap: number, utilization: number, status?: string) => void;
  
  alerts: any[];
  addAlert: (alert: any) => void;
}

export const useBillingStore = create<BillingState>((set) => ({
  currentSpend: 0,
  cap: 10000,
  utilizationPct: 0,
  status: 'normal',
  updateSpend: (spend, cap, utilization, status) => set((state) => ({
    currentSpend: spend,
    cap: cap,
    utilizationPct: utilization,
    status: status || state.status
  })),
  
  alerts: [],
  addAlert: (alert) => set((state) => ({
    alerts: [alert, ...state.alerts].slice(0, 20)
  }))
}));
