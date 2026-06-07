import { useState, useEffect, useCallback, useRef } from 'react';
import { governanceApi } from '../lib/governanceApi';

/**
 * Generic polling hook.
 * @param {Function} fetcher - async function returning data
 * @param {number} interval - ms between polls (0 = no polling)
 * @param {boolean} immediate - fetch immediately on mount
 */
export function usePolling(fetcher, interval = 5000, immediate = true) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const timerRef = useRef(null);
  const mountedRef = useRef(true);

  const fetch_ = useCallback(async () => {
    try {
      const result = await fetcher();
      if (mountedRef.current) {
        setData(result);
        setError(null);
      }
    } catch (err) {
      if (mountedRef.current) setError(err.message);
    } finally {
      if (mountedRef.current) setLoading(false);
    }
  }, [fetcher]);

  useEffect(() => {
    mountedRef.current = true;
    if (immediate) fetch_();
    if (interval > 0) {
      timerRef.current = setInterval(fetch_, interval);
    }
    return () => {
      mountedRef.current = false;
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [fetch_, interval, immediate]);

  return { data, loading, error, refresh: fetch_ };
}

export function useOverview(interval = 5000) {
  return usePolling(governanceApi.getOverview, interval);
}

export function useRequests(params = {}, interval = 8000) {
  const fetcher = useCallback(() => governanceApi.getRequests(params), [JSON.stringify(params)]);
  return usePolling(fetcher, interval);
}

export function useMetrics(interval = 5000) {
  return usePolling(governanceApi.getMetrics, interval);
}

export function useCacheInsights(interval = 10000) {
  return usePolling(governanceApi.getCacheInsights, interval);
}

export function useRoutingStatus(interval = 6000) {
  return usePolling(governanceApi.getRoutingStatus, interval);
}

export function useSafetyEvents(interval = 10000) {
  return usePolling(() => governanceApi.getSafetyEvents(50), interval);
}

export function useDlqStatus(interval = 8000) {
  return usePolling(governanceApi.getDlqStatus, interval);
}

export function useCostUsage(interval = 10000) {
  return usePolling(governanceApi.getCostUsage, interval);
}

export function useLearningDrift(interval = 15000) {
  return usePolling(governanceApi.getLearningDrift, interval);
}

export function useAuditLogs(interval = 30000) {
  return usePolling(governanceApi.getAuditLogs, interval);
}
