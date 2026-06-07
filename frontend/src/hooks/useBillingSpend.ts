import { useEffect } from 'react';
import { useBillingStore } from '../store/billingStore';
import { billingWs } from '../lib/wsClient';

export function useBillingSpend(orgId: string) {
  const store = useBillingStore();

  useEffect(() => {
    billingWs.connect('token');
    // Ensure we sync initial state via REST here in a real app
    return () => billingWs.disconnect();
  }, [orgId]);

  return store;
}
