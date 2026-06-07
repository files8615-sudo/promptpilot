import React from "react";
import type { Metadata } from "next";
import Link from "next/link";
import styles from "./page.module.css";
import TopologyGraph from "@/components/TopologyGraph";
import MetricsChart from "@/components/MetricsChart";

export const metadata: Metadata = {
  title: "Enterprise AI Command Center | Aegis OS",
  description: "Unified command center and multi-cluster federation topology for autonomous workflows.",
};

export default function Home() {
  return (
    <div className={styles.container}>
      <header className={styles.hero}>
        <h1 className="gradient-text">Aegis OS Global Runtime</h1>
        <p className={styles.subtitle}>Unified control plane for deterministic, autonomous AI graph execution.</p>
      </header>

      {/* Global Federation Topology Map */}
      <section 
        className="glass-panel" 
        style={{ 
          height: '420px', 
          width: '100%', 
          overflow: 'hidden', 
          display: 'flex', 
          flexDirection: 'column',
          position: 'relative'
        }}
        aria-label="Federation Topology"
        id="topology-section"
      >
        <h2 style={{ padding: '20px 24px 8px 24px', fontSize: '1.1rem', fontWeight: 650, color: 'rgba(255, 255, 255, 0.95)' }}>
          Multi-Cluster Federation Topology
        </h2>
        <div style={{ flex: 1, position: 'relative', width: '100%', height: '100%', minHeight: '360px' }}>
          <TopologyGraph />
        </div>
      </section>

      <div className={styles.bentoGrid}>
        <div className={`glass-panel ${styles.bentoItem} ${styles.large}`} id="health-grid-item">
          <h2>System Health</h2>
          <div className={styles.healthStatus}>
            <div className={styles.bigRing}>
              <div className={styles.innerRing}>
                <span className={styles.statusText}>99.99%</span>
                <span className={styles.statusLabel}>UPTIME</span>
              </div>
            </div>
            <div className={styles.metricsList}>
              <div className={styles.metricItem}>
                <span className="status-dot active"></span>
                <span>DAG Engine: Nominal</span>
              </div>
              <div className={styles.metricItem}>
                <span className="status-dot active"></span>
                <span>Policy Compiler: Ready</span>
              </div>
              <div className={styles.metricItem}>
                <span className="status-dot active"></span>
                <span>State Checkpointer: Syncing</span>
              </div>
            </div>
          </div>
        </div>

        <Link href="/workflows" className={`glass-panel ${styles.bentoItem} ${styles.clickable}`} id="workflows-grid-item">
          <div className={styles.cardHeader}>
            <h2>Active Workflows</h2>
            <span className={styles.arrow}>→</span>
          </div>
          <div className={styles.numberDisplay}>
            14 <span className={styles.subtext}>Running</span>
          </div>
          <p className={styles.desc}>Distributed across 3 regions</p>
        </Link>

        <Link href="/governance" className={`glass-panel ${styles.bentoItem} ${styles.clickable} ${styles.alertBg}`} id="escalations-grid-item">
          <div className={styles.cardHeader}>
            <h2>Pending Escalations</h2>
            <span className={styles.arrow}>→</span>
          </div>
          <div className={`${styles.numberDisplay} ${styles.alertText}`}>
            2 <span className={styles.subtext}>Requires Action</span>
          </div>
          <p className={styles.desc}>Human-in-the-loop intervention required</p>
        </Link>

        <Link href="/telemetry" className={`glass-panel ${styles.bentoItem} ${styles.clickable} ${styles.wide}`} id="telemetry-grid-item">
          <div className={styles.cardHeader}>
            <h2>Global Telemetry</h2>
            <span className={styles.arrow}>→</span>
          </div>
          <div style={{ marginTop: 'auto', height: '60px' }} id="sparkline-wrapper">
            <MetricsChart type="line" />
          </div>
        </Link>
      </div>
    </div>
  );
}
