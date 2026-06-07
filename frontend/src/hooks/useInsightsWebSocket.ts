import { useEffect, useState } from 'react';
import { insightsWs } from '../lib/wsClient';

export function useInsightsWebSocket(orgId: string) {
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    // In a real app, token would be fetched securely
    insightsWs.connect('token');
    setConnected(true);

    return () => {
      insightsWs.disconnect();
      setConnected(false);
    };
  }, [orgId]);

  return { connected };
}
