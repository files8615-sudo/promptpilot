"use client";
import styles from "./TopNav.module.css";
import CommandHUD from "@/components/CommandHUD";

export default function TopNav() {
  return (
    <header className={`glass-panel ${styles.topnav}`}>
      <div className={styles.searchContainer}>
        <input 
          type="text" 
          placeholder="Search execution traces, nodes, policies..." 
          className={styles.searchInput}
        />
      </div>
      <div className={styles.metricsRibbon}>
        <div className={styles.metric}>
          <span className={styles.metricLabel}>Active Agents</span>
          <span className={styles.metricValue}>142</span>
        </div>
        <div className={styles.metric}>
          <span className={styles.metricLabel}>Avg Latency</span>
          <span className={styles.metricValue}>124ms</span>
        </div>
        <div className={styles.metric}>
          <span className={styles.metricLabel}>Escalations</span>
          <span className={`${styles.metricValue} ${styles.alert}`}>2</span>
        </div>
      </div>
      
      <CommandHUD />
      
      <div className={styles.userProfile}>
        <div className={styles.avatar}>OP</div>
      </div>
    </header>
  );
}
