"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import styles from "./Sidebar.module.css";

const navItems = [
  { name: "Overview", path: "/" },
  { name: "Workflows", path: "/workflows" },
  { name: "Governance", path: "/governance" },
  { name: "Telemetry", path: "/telemetry" },
];

export default function Sidebar() {
  const pathname = usePathname();

  return (
    <aside className={`glass-panel ${styles.sidebar}`}>
      <div className={styles.logoContainer}>
        <div className={styles.logoMark} />
        <h1 className="gradient-text">Aegis OS</h1>
      </div>
      <nav className={styles.navGroup}>
        <h3 className={styles.navTitle}>COMMAND CENTER</h3>
        {navItems.map((item) => (
          <Link
            key={item.path}
            href={item.path}
            className={`${styles.navItem} ${pathname === item.path ? styles.active : ""}`}
          >
            {item.name}
          </Link>
        ))}
      </nav>
      
      <div className={styles.systemStatus}>
        <div className={styles.statusRow}>
          <span className="status-dot active animate-pulse-subtle"></span>
          <span className={styles.statusText}>All Systems Nominal</span>
        </div>
        <div className={styles.regionInfo}>us-east-1 (Active)</div>
      </div>
    </aside>
  );
}
