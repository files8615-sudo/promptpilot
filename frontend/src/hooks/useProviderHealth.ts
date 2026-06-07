import { useInsightsStore } from '../store/insightsStore';

export function useProviderHealth() {
  const { providerHealth } = useInsightsStore();
  return providerHealth;
}
