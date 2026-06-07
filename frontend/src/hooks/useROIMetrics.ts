import { useState, useEffect } from 'react';

export function useROIMetrics(orgId: string) {
  const [metrics, setMetrics] = useState(null);
  
  useEffect(() => {
    // API fetch simulation
    setMetrics({ roi: 2.5, savings: 300 });
  }, [orgId]);

  return metrics;
}
