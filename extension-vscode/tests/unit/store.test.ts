import { beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_PRICING_MODEL, useStore } from '../../src/store';

function resetState(): void {
  useStore.getState().reset();
  vi.restoreAllMocks();
}

describe('useStore', () => {
  beforeEach(() => {
    resetState();
  });

  it('tracks token state and cached entries deterministically', () => {
    useStore.getState().setJwtToken('token-123');
    expect(useStore.getState().jwtToken).toBe('token-123');
    expect(useStore.getState().isAuthenticated).toBe(true);

    useStore.getState().addToCache({
      query: 'prompt',
      embedding: [],
      response: {
        id: 'a',
        originalPrompt: 'prompt',
        optimizedPrompt: 'optimized',
        tokensSaved: 10,
        precisionMetric: 0.8,
        complexity: 'basic',
        selectedModel: 'gpt-4o',
        prunedContext: [],
        timestamp: Date.now(),
      },
      timestamp: Date.now(),
    });

    expect(useStore.getState().findCachedResult('prompt')?.response.optimizedPrompt).toBe('optimized');
  });

  it('purges stale cache entries', () => {
    const store = useStore.getState();
    const staleTimestamp = Date.now() - 11 * 60 * 1000;

    store.addToCache({
      query: 'stale',
      embedding: [],
      response: {
        id: 'stale',
        originalPrompt: 'stale',
        optimizedPrompt: 'stale-opt',
        tokensSaved: 0,
        precisionMetric: 0,
        complexity: 'basic',
        selectedModel: 'gpt-4o',
        prunedContext: [],
        timestamp: staleTimestamp,
      },
      timestamp: staleTimestamp,
    });

    expect(store.findCachedResult('stale')).toBeUndefined();
    expect(store.cache.has('stale')).toBe(false);
  });

  it('derives backend ROI and behavioral insights', () => {
    vi.spyOn(Math, 'random').mockReturnValue(0);

    useStore.getState().recordBackendROI(
      {
        cost_saved_usd: 1.5,
        tokens_saved: 1000,
        compression_pct: 50,
        quality_delta: 0.1,
        retries_avoided: 2,
      },
      false
    );
    useStore.getState().recordBackendROI(
      {
        cost_saved_usd: 1.5,
        tokens_saved: 1000,
        compression_pct: 50,
        quality_delta: 0.1,
        retries_avoided: 2,
      },
      false
    );
    useStore.getState().recordBackendROI(
      {
        cost_saved_usd: 1.5,
        tokens_saved: 1000,
        compression_pct: 50,
        quality_delta: 0.1,
        retries_avoided: 2,
      },
      false
    );

    expect(useStore.getState().sessionStats.totalAnalyses).toBe(3);
    expect(useStore.getState().getBehavioralInsight()).toContain('long context windows');
    expect(useStore.getState().getSmartInsight()).toBeNull();
  });

  it('produces upgrade and profitability messages from accumulated session value', () => {
    const originalNow = Date.now();
    vi.spyOn(Date, 'now').mockReturnValue(originalNow + 60 * 60 * 1000);

    useStore.setState({
      sessionStats: {
        sessionStart: originalNow - 2 * 60 * 60 * 1000,
        totalAnalyses: 10,
        totalTokensSaved: 100,
        totalCostSaved: 25,
        totalRetriesAvoided: 4,
        cacheHits: 2,
        lowValueCount: 0,
        promptPatterns: [],
      },
      pricingModel: DEFAULT_PRICING_MODEL,
    });

    const store = useStore.getState();
    expect(store.getAlreadyProfitableMessage()).toContain('Pro pays for itself');
    expect(store.getUpgradeTrigger()).toContain('Upgrade to Pro');
    expect(store.getEnterpriseUpsell()).toContain('20-person engineering team');
  });
});
