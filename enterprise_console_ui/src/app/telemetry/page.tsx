import React from "react";
import type { Metadata } from "next";
import MetricsChart from "@/components/MetricsChart";
import AnomalyIntelligence from "@/components/AnomalyIntelligence";
import styles from "./Telemetry.module.css";

export const metadata: Metadata = {
  title: "OpenTelemetry & Observability | Aegis OS",
  description: "Real-time insights into regional latency, error velocity, and EWMA z-score alerts.",
};

export default function TelemetryPage() {
  return (
    <div className={styles.container}>
      <header className={styles.header}>
        <h1 className="gradient-text">OpenTelemetry & Observability</h1>
        <p className={styles.subtitle}>Real-time global insights into latency, errors, and regional throughput.</p>
      </header>

      <div className={styles.dashboardGrid}>
        <div className={`glass-panel ${styles.kpiBox}`} id="latency-kpi">
          <h3>Global P99 Latency</h3>
          <div className={styles.kpiValue}>245<span className={styles.unit}>ms</span></div>
          <div className={`${styles.trend} ${styles.up}`}>+12ms vs yesterday</div>
        </div>
        
        <div className={`glass-panel ${styles.kpiBox}`} id="workers-kpi">
          <h3>Active Workers</h3>
          <div className={styles.kpiValue}>1,024</div>
          <div className={`${styles.trend} ${styles.neutral}`}>No change</div>
        </div>

        <div className={`glass-panel ${styles.kpiBox}`} id="tokens-kpi">
          <h3>Token Velocity</h3>
          <div className={styles.kpiValue}>142<span className={styles.unit}>k/s</span></div>
          <div className={`${styles.trend} ${styles.up}`}>+5% vs yesterday</div>
        </div>

        <div className={`glass-panel ${styles.kpiBox}`} id="errors-kpi">
          <h3>Error Rate</h3>
          <div className={styles.kpiValue}>0.01<span className={styles.unit}>%</span></div>
          <div className={`${styles.trend} ${styles.down}`}>-0.02% vs yesterday</div>
        </div>
      </div>

      <div className={styles.chartsArea}>
        <div className={`glass-panel ${styles.chartContainer}`} id="regional-volume-chart">
          <h2>Regional Request Volume (ops/s)</h2>
          <MetricsChart type="bar" />
        </div>
        
        <div className={`glass-panel ${styles.chartContainer}`} id="latency-dist-chart">
          <h2>Latency Distribution (ms)</h2>
          <MetricsChart type="line" />
        </div>
      </div>

      {/* Real-time EWMA Anomaly Alerts Cockpit */}
      <section className="glass-panel" style={{ marginTop: '24px', padding: '20px' }} id="anomaly-intel-section" aria-label="Anomaly Alerts Feed">
        <AnomalyIntelligence />
      </section>
    </div>
  );
}
