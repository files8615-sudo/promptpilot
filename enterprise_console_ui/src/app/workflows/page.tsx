import React from "react";
import type { Metadata } from "next";
import WorkflowsClient from "@/components/WorkflowsClient";
import styles from "./Workflows.module.css";

export const metadata: Metadata = {
  title: "Execution & DAG Visualization | Aegis OS",
  description: "Real-time monitoring of distributed autonomous graph workflows and historical WAL replays.",
};

export default function WorkflowsPage() {
  return (
    <div className={styles.container}>
      <header className={styles.header}>
        <h1 className="gradient-text">Execution & DAG Visualization</h1>
        <p className={styles.subtitle}>Real-time monitoring of distributed autonomous graph workflows.</p>
      </header>

      <WorkflowsClient />
    </div>
  );
}
