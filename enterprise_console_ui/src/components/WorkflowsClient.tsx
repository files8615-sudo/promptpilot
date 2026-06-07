"use client";

import React, { useState } from "react";
import DAGVisualizer from "@/components/DAGVisualizer";
import ForensicReplayDebugger from "@/components/ForensicReplayDebugger";
import styles from "@/app/workflows/Workflows.module.css";

export default function WorkflowsClient() {
  const [activeTab, setActiveTab] = useState<'live' | 'historical'>('live');

  return (
    <>
      {/* Sliding Premium Tab Switcher */}
      <div 
        className="glass-panel" 
        style={{ 
          display: 'inline-flex', 
          padding: '4px', 
          borderRadius: '8px', 
          marginBottom: '20px',
          background: 'rgba(255, 255, 255, 0.03)',
          border: '1px solid rgba(255, 255, 255, 0.05)'
        }}
        id="workflows-tab-switcher"
      >
        <button
          onClick={() => setActiveTab('live')}
          style={{
            background: activeTab === 'live' ? 'rgba(59, 130, 246, 0.15)' : 'transparent',
            border: 'none',
            borderRadius: '6px',
            color: activeTab === 'live' ? 'var(--accent-blue)' : 'rgba(255, 255, 255, 0.6)',
            padding: '6px 16px',
            fontSize: '12px',
            fontWeight: 600,
            cursor: 'pointer',
            transition: 'all 0.2s',
          }}
          id="workflows-live-tab"
        >
          Live DAG Monitor
        </button>
        <button
          onClick={() => setActiveTab('historical')}
          style={{
            background: activeTab === 'historical' ? 'rgba(139, 92, 246, 0.15)' : 'transparent',
            border: 'none',
            borderRadius: '6px',
            color: activeTab === 'historical' ? 'var(--accent-purple)' : 'rgba(255, 255, 255, 0.6)',
            padding: '6px 16px',
            fontSize: '12px',
            fontWeight: 600,
            cursor: 'pointer',
            transition: 'all 0.2s',
          }}
          id="workflows-historical-tab"
        >
          Historical WAL Debugger
        </button>
      </div>

      <div className={styles.grid}>
        <div className={`glass-panel ${styles.mainGraph}`} id="workflows-content-panel">
          {activeTab === 'live' ? (
            <>
              <div className={styles.panelHeader}>
                <h2>Active Topology: wf-alpha-092</h2>
                <div className={styles.controls}>
                  <button className={styles.controlBtn} id="workflow-pause-btn">Pause</button>
                  <button className={`${styles.controlBtn} ${styles.danger}`} id="workflow-terminate-btn">Terminate</button>
                </div>
              </div>
              <div className={styles.graphArea}>
                <DAGVisualizer />
              </div>
            </>
          ) : (
            <div style={{ padding: '4px' }}>
              <ForensicReplayDebugger />
            </div>
          )}
        </div>

        <aside className={styles.sidePanel}>
          <div className={`glass-panel ${styles.inspector}`} id="node-inspector-panel">
            <h2>Node Inspector</h2>
            <div className={styles.emptyState}>
              Select a node to view lineage, input hashes, and output states.
            </div>
          </div>
          
          <div className={`glass-panel ${styles.activeWorkers}`} id="regional-placement-panel">
            <h2>Regional Placement</h2>
            <ul className={styles.workerList}>
              <li><span className="status-dot active"></span> us-east-1 (3 Nodes)</li>
              <li><span className="status-dot active"></span> eu-west-1 (1 Node)</li>
              <li><span className="status-dot paused"></span> ap-south-1 (Standby)</li>
            </ul>
          </div>
        </aside>
      </div>
    </>
  );
}
