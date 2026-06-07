"use client";

import { useEffect, useState } from "react";
import styles from "./EscalationQueue.module.css";

interface Escalation {
  id: string;
  workflowId: string;
  agent: string;
  reason: string;
  context: Record<string, unknown>;
  time: string;
  risk: string;
}

export default function EscalationQueue() {
  const [escalations, setEscalations] = useState<Escalation[]>([]);

  const fetchEscalations = async () => {
    try {
      const res = await fetch("/api/command-center/escalations");
      const data = await res.json();
      setEscalations(data.escalations || []);
    } catch (err) {
      console.error("Failed to fetch escalations:", err);
    }
  };

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    fetchEscalations();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleAction = async (id: string, action: "approve" | "reject") => {
    try {
      await fetch(`/api/command-center/escalations/${id}/${action}`, {
        method: "POST"
      });
      // Optimistic update
      setEscalations(prev => prev.filter(e => e.id !== id));
    } catch (err) {
      console.error(`Failed to ${action} escalation:`, err);
    }
  };

  if (escalations.length === 0) {
    return <div style={{ color: 'white', padding: 24 }}>No pending escalations.</div>;
  }

  return (
    <div className={styles.queueContainer}>
      {escalations.map((esc) => (
        <div key={esc.id} className={styles.escalationCard}>
          <div className={styles.cardHeader}>
            <div className={styles.idGroup}>
              <span className={styles.escId}>{esc.id}</span>
              <span className={styles.time}>{esc.time}</span>
            </div>
            <span className={`${styles.riskBadge} ${styles[esc.risk]}`}>
              {esc.risk.toUpperCase()} RISK
            </span>
          </div>
          
          <div className={styles.cardBody}>
            <div className={styles.detailRow}>
              <span className={styles.label}>Workflow:</span>
              <span className={styles.value}>{esc.workflowId}</span>
            </div>
            <div className={styles.detailRow}>
              <span className={styles.label}>Agent:</span>
              <span className={styles.value}>{esc.agent}</span>
            </div>
            <div className={styles.reasonBox}>
              <strong>Escalation Reason:</strong> {esc.reason}
            </div>
            
            <div className={styles.contextBox}>
              <pre>{JSON.stringify(esc.context, null, 2)}</pre>
            </div>
          </div>
          
          <div className={styles.cardFooter}>
            <button className={`${styles.btn} ${styles.reject}`} onClick={() => handleAction(esc.id, 'reject')}>Reject Execution</button>
            <button className={`${styles.btn} ${styles.approve}`} onClick={() => handleAction(esc.id, 'approve')}>Approve Override</button>
          </div>
        </div>
      ))}
    </div>
  );
}
