"use client";

import { useEffect, useState, useRef } from "react";
import styles from "./MetricsChart.module.css";

interface MetricsChartProps {
  type: "line" | "bar";
}

export default function MetricsChart({ type }: MetricsChartProps) {
  const [dataPoints, setDataPoints] = useState<number[]>([10, 15, 8, 22, 40, 25, 45, 30, 50, 48, 60]);
  const ws = useRef<WebSocket | null>(null);

  useEffect(() => {
    // Determine the WS URL (handling localhost or remote)
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${protocol}//${window.location.host}/ws/command-center/telemetry`;
    
    ws.current = new WebSocket(wsUrl);
    
    ws.current.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.p99_latency_ms) {
           setDataPoints(prev => {
             const next = [...prev, data.p99_latency_ms / 10]; // scale for chart
             if (next.length > 20) return next.slice(next.length - 20);
             return next;
           });
        }
      } catch (err) {
        console.error("Failed to parse telemetry:", err);
      }
    };

    return () => {
      ws.current?.close();
    };
  }, []);

  return (
    <div className={styles.chartWrapper}>
      {dataPoints.map((val, idx) => (
        <div key={idx} className={styles.barContainer}>
          <div 
            className={`${styles.bar} ${type === 'line' ? styles.linePoint : ''}`} 
            style={{ height: `${val}%` }}
          >
            {type === 'line' && <div className={styles.point}></div>}
          </div>
        </div>
      ))}
    </div>
  );
}
