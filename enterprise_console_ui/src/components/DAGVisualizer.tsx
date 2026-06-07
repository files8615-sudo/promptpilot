import { useEffect, useState } from "react";
import styles from "./DAGVisualizer.module.css";

interface Workflow {
  id: string;
  status: string;
  nodes: Node[];
  edges: Edge[];
}

interface Node {
  id: string;
  label: string;
  x: number;
  y: number;
  status: string;
}

interface Edge {
  source: string;
  target: string;
}

export default function DAGVisualizer() {
  const [workflow, setWorkflow] = useState<Workflow | null>(null);

  useEffect(() => {
    fetch("/api/command-center/workflows")
      .then(res => res.json())
      .then(data => {
        if (data.workflows && data.workflows.length > 0) {
          setWorkflow(data.workflows[0]);
        }
      })
      .catch(err => console.error("Failed to fetch workflows:", err));
  }, []);

  if (!workflow) {
    return <div style={{ color: 'white', padding: 24 }}>Loading topology...</div>;
  }

  const nodes = workflow.nodes;
  const edges = workflow.edges;

  return (
    <div className={styles.canvas}>
      {/* Edges (SVG) */}
      <svg className={styles.svgLayer}>
        {edges.map((edge, idx) => {
          const sourceNode = nodes.find((n) => n.id === edge.source);
          const targetNode = nodes.find((n) => n.id === edge.target);
          if (!sourceNode || !targetNode) return null;

          return (
            <line
              key={idx}
              x1={sourceNode.x + 140} // approximate right edge of node
              y1={sourceNode.y + 30}  // approximate vertical center
              x2={targetNode.x}
              y2={targetNode.y + 30}
              className={styles.edge}
              stroke="rgba(255, 255, 255, 0.2)"
              strokeWidth="2"
            />
          );
        })}
      </svg>

      {nodes.map((node) => (
        <div
          key={node.id}
          className={`${styles.node} ${styles[node.status]}`}
          style={{ left: node.x, top: node.y }}
        >
          <div className={styles.nodeHeader}>
            <span className={`${styles.nodeStatusDot} ${styles[node.status]}`}></span>
            {node.id}
          </div>
          <div className={styles.nodeLabel}>{node.label}</div>
          {node.status === 'active' && (
            <div className={styles.pulseRing}></div>
          )}
        </div>
      ))}
    </div>
  );
}
