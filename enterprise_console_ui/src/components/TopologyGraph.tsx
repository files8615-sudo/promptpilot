'use client';
/**
 * enterprise_console_ui/src/components/TopologyGraph.tsx
 * ────────────────────────────────────────────────────────
 * Live ReactFlow topology visualization of the multi-cluster federation.
 *
 * Features:
 *  - Real-time cluster nodes with CPU/memory/workflow gauges
 *  - Animated NATS JetStream edges showing message flow direction
 *  - Color-coded health state (green/amber/red)
 *  - SSE subscription to /api/topology-stream for live updates
 *  - Click-to-inspect: cluster details panel (workflows, errors, latency)
 *  - Mini-map for navigation in large federations
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import ReactFlow, {
  Background,
  Controls,
  MiniMap,
  addEdge,
  useNodesState,
  useEdgesState,
  type Node,
  type Edge,
  type Connection,
  MarkerType,
  Handle,
  Position,
} from 'reactflow';
import 'reactflow/dist/style.css';
import styles from './TopologyGraph.module.css';

// ─── Types ────────────────────────────────────────────────────────────────────
interface ClusterData {
  id: string;
  region: string;
  label: string;
  type: 'cluster' | 'nats' | 'redis';
  cpu?: number;
  memory?: number;
  activeWorkflows?: number;
  maxCapacity?: number;
  healthy: boolean;
  latency_ms?: number;
}

// ─── Custom Node: Cluster ──────────────────────────────────────────────────────
function ClusterNode({ data }: { data: ClusterData }) {
  const healthColor = data.healthy
    ? data.cpu && data.cpu > 80 ? 'var(--accent-yellow)' : 'var(--accent-green)'
    : 'var(--accent-red)';

  const cpuPct = data.cpu ?? 0;
  const memPct = data.memory ?? 0;
  const wfPct  = data.activeWorkflows && data.maxCapacity
    ? (data.activeWorkflows / data.maxCapacity) * 100 : 0;

  return (
    <div 
      className={styles.clusterNode}
      style={{
        border: `2px solid ${healthColor}`,
        boxShadow: `0 0 20px ${healthColor}33`,
      }}
    >
      <Handle type="target" position={Position.Left} style={{ background: 'var(--accent-blue)' }} />
      <Handle type="source" position={Position.Right} style={{ background: 'var(--accent-blue)' }} />

      {/* Header */}
      <div className={styles.clusterHeader}>
        <div 
          className={styles.clusterDot}
          style={{
            background: healthColor,
            boxShadow: `0 0 8px ${healthColor}`,
            animation: data.healthy ? 'pulse 2s infinite' : 'none',
          }} 
        />
        <span className={styles.clusterTitle}>{data.label}</span>
        <span className={styles.clusterRegion}>{data.region}</span>
      </div>

      {/* Gauges */}
      <Gauge label="CPU"    value={cpuPct}  color={cpuPct > 80 ? 'var(--accent-yellow)' : 'var(--accent-blue)'} />
      <Gauge label="RAM"    value={memPct}  color={memPct > 80 ? 'var(--accent-yellow)' : 'var(--accent-purple)'} />
      <Gauge label="Tasks"  value={wfPct}   color={wfPct  > 80 ? 'var(--accent-red)' : 'var(--accent-green)'} />

      {/* Stats row */}
      <div className={styles.statsRow}>
        <Stat label="WF" value={data.activeWorkflows ?? 0} />
        <Stat label="CPU" value={`${cpuPct.toFixed(0)}%`} />
        {data.latency_ms !== undefined && <Stat label="P99" value={`${data.latency_ms.toFixed(0)}ms`} />}
      </div>
    </div>
  );
}

function Gauge({ label, value, color }: { label: string; value: number; color: string }) {
  return (
    <div className={styles.gaugeContainer}>
      <div className={styles.gaugeInfo}>
        <span>{label}</span>
        <span>{value.toFixed(0)}%</span>
      </div>
      <div className={styles.gaugeTrack}>
        <div 
          className={styles.gaugeFill}
          style={{
            width: `${Math.min(value, 100)}%`,
            background: color,
          }} 
        />
      </div>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number | string }) {
  return (
    <div className={styles.statBox}>
      <div className={styles.statValue}>{value}</div>
      <div className={styles.statLabel}>{label}</div>
    </div>
  );
}

// ─── Custom Node: NATS ───────────────────────────────────────────────────────
function NatsNode({ data }: { data: ClusterData }) {
  return (
    <div className={styles.natsNode}>
      <Handle type="target" position={Position.Top} style={{ background: 'var(--accent-blue)' }} />
      <Handle type="source" position={Position.Bottom} style={{ background: 'var(--accent-blue)' }} />
      <div className={styles.natsTitle}>NATS JetStream</div>
      <div className={styles.natsRegion}>{data.region}</div>
    </div>
  );
}

// nodeTypes memoized inside the component function below to support hot-refresh stability

// ─── Initial edges ─────────────────────────────────────────────────────────────
const INITIAL_EDGES: Edge[] = [
  {
    id: 'e-us-eu', source: 'us-east-1', target: 'eu-west-1', animated: true,
    style: { stroke: 'var(--accent-blue)', strokeWidth: 2 },
    markerEnd: { type: MarkerType.ArrowClosed, color: 'var(--accent-blue)' },
    label: '18ms',
  },
  {
    id: 'e-eu-ap', source: 'eu-west-1', target: 'ap-east-1', animated: true,
    style: { stroke: 'var(--accent-blue)', strokeWidth: 2 },
    markerEnd: { type: MarkerType.ArrowClosed, color: 'var(--accent-blue)' },
    label: '145ms',
  },
  {
    id: 'e-us-ap', source: 'us-east-1', target: 'ap-east-1', animated: true,
    style: { stroke: 'var(--accent-blue)', strokeWidth: 1.5 },
    markerEnd: { type: MarkerType.ArrowClosed, color: 'var(--accent-blue)' },
    label: '175ms',
  },
  { id: 'e-us-nats', source: 'us-east-1', target: 'nats-us-east', style: { stroke: 'var(--accent-blue)' } },
  { id: 'e-eu-nats', source: 'eu-west-1', target: 'nats-eu-west', style: { stroke: 'var(--accent-blue)' } },
  { id: 'e-ap-nats', source: 'ap-east-1', target: 'nats-ap-east', style: { stroke: 'var(--accent-blue)' } },
  { id: 'e-nats-us-eu', source: 'nats-us-east', target: 'nats-eu-west', animated: true,
    style: { stroke: 'rgba(59, 130, 246, 0.25)', strokeDasharray: '5,5' } },
  { id: 'e-nats-eu-ap', source: 'nats-eu-west', target: 'nats-ap-east', animated: true,
    style: { stroke: 'rgba(59, 130, 246, 0.25)', strokeDasharray: '5,5' } },
];

// ─── Main Component ────────────────────────────────────────────────────────────
export default function TopologyGraph() {
  const nodeTypes = useMemo(() => ({ cluster: ClusterNode, nats: NatsNode }), []);
  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState(INITIAL_EDGES);
  const [selectedCluster, setSelectedCluster] = useState<ClusterData | null>(null);
  const [connected, setConnected] = useState(false);
  const evtRef = useRef<EventSource | null>(null);

  // Build ReactFlow nodes from cluster data
  const applySnapshot = useCallback((clusters: ClusterData[]) => {
    setNodes(
      clusters.map((c) => ({
        id: c.id,
        type: c.type,
        position: (c as any).position ?? { x: 0, y: 0 },
        data: c,
        draggable: true,
      }))
    );
  }, [setNodes]);

  // Apply incremental updates
  const applyNodeUpdate = useCallback((update: Partial<ClusterData> & { cluster_id: string }) => {
    setNodes((nds) =>
      nds.map((n) =>
        n.id === update.cluster_id
          ? { ...n, data: { ...n.data, ...update } }
          : n
      )
    );
  }, [setNodes]);

  useEffect(() => {
    const es = new EventSource('/api/topology-stream');
    evtRef.current = es;

    es.addEventListener('topology:snapshot', (e) => {
      const { clusters } = JSON.parse(e.data);
      applySnapshot(clusters);
      setConnected(true);
    });

    es.addEventListener('topology:node_update', (e) => {
      applyNodeUpdate(JSON.parse(e.data));
    });

    es.addEventListener('topology:alert', (e) => {
      const alert = JSON.parse(e.data);
      console.warn('[TopologyGraph] Alert:', alert);
    });

    es.onerror = () => setConnected(false);

    return () => {
      es.close();
      evtRef.current = null;
    };
  }, [applySnapshot, applyNodeUpdate]);

  const onConnect = useCallback(
    (params: Connection) => setEdges((eds) => addEdge(params, eds)),
    [setEdges]
  );

  return (
    <div className={styles.container}>
      {/* Connection status pill */}
      <div className={styles.statusPill}>
        <span className={`${styles.statusPillDot} ${connected ? styles.live : styles.offline}`} />
        {connected ? 'Live' : 'Reconnecting…'}
      </div>

      <ReactFlow
        nodes={nodes}
        edges={edges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={onConnect}
        nodeTypes={nodeTypes}
        onNodeClick={(_, node) => setSelectedCluster(node.data as ClusterData)}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        minZoom={0.3}
        maxZoom={2.0}
        style={{ background: 'transparent' }}
      >
        <Background color="#1e293b" gap={20} size={1} />
        <Controls style={{ background: 'var(--surface-primary)', border: '1px solid var(--border-subtle)', color: 'var(--foreground)' }} />
        <MiniMap
          nodeColor={(n) => (n.data?.healthy ? 'var(--accent-blue)' : 'var(--accent-red)')}
          style={{ background: 'var(--surface-primary)', border: '1px solid var(--border-subtle)' }}
        />
      </ReactFlow>

      {/* Cluster detail panel */}
      {selectedCluster && (
        <div className={styles.detailsPanel}>
          <div className={styles.panelHeader}>
            <span className={styles.panelTitle}>{selectedCluster.label}</span>
            <button
              onClick={() => setSelectedCluster(null)}
              className={styles.closeBtn}
            >×</button>
          </div>
          <div className={styles.panelList}>
            {[
              ['Region', selectedCluster.region],
              ['CPU', `${selectedCluster.cpu?.toFixed(1) ?? '—'}%`],
              ['Memory', `${selectedCluster.memory?.toFixed(1) ?? '—'}%`],
              ['Active WF', selectedCluster.activeWorkflows ?? '—'],
              ['Capacity', selectedCluster.maxCapacity ?? '—'],
              ['Status', selectedCluster.healthy ? '✓ Healthy' : '⚠ Degraded'],
            ].map(([k, v]) => (
              <div key={k as string} className={styles.panelItem}>
                <span className={styles.panelLabel}>{k}</span>
                <span className={styles.panelValue}>{v}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      <style>{`
        @keyframes pulse { 0%,100%{opacity:1}50%{opacity:0.5} }
      `}</style>
    </div>
  );
}
