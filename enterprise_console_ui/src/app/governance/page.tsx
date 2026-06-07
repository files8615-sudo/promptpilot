import React from "react";
import type { Metadata } from "next";
import EscalationQueue from "@/components/EscalationQueue";
import GlobalGovernanceDashboard from "@/components/GlobalGovernanceDashboard";
import styles from "./Governance.module.css";

export const metadata: Metadata = {
  title: "Policy Governance & Escalations | Aegis OS",
  description: "Manage human-in-the-loop interventions, compliance heatmaps, and safety policies.",
};

export default function GovernancePage() {
  return (
    <div className={styles.container}>
      <header className={styles.header}>
        <h1 className="gradient-text">Policy Governance & Escalations</h1>
        <p className={styles.subtitle}>Manage human-in-the-loop interventions and policy boundaries.</p>
      </header>

      <div className={styles.content}>
        <div className={`glass-panel ${styles.queuePanel}`} id="escalations-queue-panel">
          <div className={styles.panelHeader}>
            <h2>Active Escalations</h2>
            <span className={styles.badge} id="pending-escalations-badge">2 Requires Action</span>
          </div>
          <EscalationQueue />
        </div>

        <aside className={styles.sidePanel}>
          <div className={`glass-panel ${styles.policyStats}`} id="engine-stats-panel">
            <h2>Engine Statistics</h2>
            <div className={styles.statGrid}>
              <div className={styles.statBox}>
                <span className={styles.statValue}>1,492</span>
                <span className={styles.statLabel}>Policies Evaluated (24h)</span>
              </div>
              <div className={styles.statBox}>
                <span className={`${styles.statValue} ${styles.alert}`}>14</span>
                <span className={styles.statLabel}>Total Denials (24h)</span>
              </div>
            </div>
          </div>
          
          <div className={`glass-panel ${styles.cryptoVerif}`} id="crypto-ledger-panel">
            <h2>Cryptographic Ledger</h2>
            <p className={styles.desc}>All executed policies are Ed25519-signed. Integrity guaranteed.</p>
            <div className={styles.ledgerStatus}>
              <span className="status-dot active"></span> Signatures Valid
            </div>
          </div>
        </aside>
      </div>

      {/* Global Safety & Policy Heatmaps Dashboard */}
      <section style={{ marginTop: '24px' }} id="governance-dashboard-section" aria-label="Governance Metrics Matrix">
        <GlobalGovernanceDashboard />
      </section>
    </div>
  );
}
