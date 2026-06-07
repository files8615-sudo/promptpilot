/**
 * enterprise_console_ui/src/app/topology-stream/route.ts
 * ─────────────────────────────────────────────────────────
 * SSE (Server-Sent Events) bridge: streams live NATS topology events
 * to the browser TopologyGraph component.
 *
 * Events streamed:
 *   topology:node_update   — node status change (CPU/memory/workflows)
 *   topology:edge_update   — link latency / health change
 *   topology:workflow_move — workflow migrated between clusters
 *   topology:alert         — cluster health alert
 *
 * Connection lifecycle:
 *   - Client opens GET /api/topology-stream
 *   - Server pushes current cluster snapshot immediately
 *   - Then streams delta events as they arrive from NATS
 *   - Client disconnects → NATS subscription cleaned up
 */
import { NextRequest } from 'next/server';

const NATS_URL    = process.env.NATS_URL    ?? 'http://localhost:4222';
const REDIS_URL   = process.env.REDIS_URL   ?? 'http://localhost:6379';
const MOCK_MODE   = process.env.MOCK_TOPOLOGY !== 'false';

// ─── Cluster snapshot (initial push) ─────────────────────────────────────────
async function getClusterSnapshot(): Promise<object[]> {
  if (MOCK_MODE) {
    return MOCK_CLUSTERS;
  }
  try {
    const res = await fetch(`${process.env.BACKEND_URL ?? 'http://localhost:8000'}/api/federation/clusters`);
    if (!res.ok) return MOCK_CLUSTERS;
    return res.json();
  } catch {
    return MOCK_CLUSTERS;
  }
}

// ─── SSE handler ─────────────────────────────────────────────────────────────
export async function GET(req: NextRequest) {
  const encoder = new TextEncoder();
  let intervalId: ReturnType<typeof setInterval> | null = null;

  const stream = new ReadableStream({
    async start(controller) {
      const send = (event: string, data: object) => {
        try {
          controller.enqueue(
            encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)
          );
        } catch {
          // Client disconnected
        }
      };

      // Push initial snapshot
      const snapshot = await getClusterSnapshot();
      send('topology:snapshot', { clusters: snapshot, timestamp: Date.now() });

      // In MOCK_MODE: push simulated updates every 2s
      // In REAL_MODE: subscribe to NATS and push events as they arrive
      if (MOCK_MODE) {
        intervalId = setInterval(() => {
          send('topology:node_update', generateMockUpdate());
        }, 2000);
      } else {
        // Real NATS subscription (via backend SSE proxy)
        // The backend /api/nats/subscribe endpoint bridges NATS → HTTP SSE
        try {
          const natsRes = await fetch(
            `${process.env.BACKEND_URL}/api/nats/subscribe?subject=topology.%3E`,
            { signal: req.signal }
          );
          const reader = natsRes.body?.getReader();
          if (reader) {
            while (true) {
              const { done, value } = await reader.read();
              if (done) break;
              const text = new TextDecoder().decode(value);
              try {
                const event = JSON.parse(text);
                send(`topology:${event.type}`, event.data);
              } catch { /* skip malformed */ }
            }
          }
        } catch {
          // Fall back to polling
          intervalId = setInterval(async () => {
            const clusters = await getClusterSnapshot();
            send('topology:snapshot', { clusters, timestamp: Date.now() });
          }, 5000);
        }
      }
    },
    cancel() {
      if (intervalId) clearInterval(intervalId);
    },
  });

  return new Response(stream, {
    headers: {
      'Content-Type':  'text/event-stream',
      'Cache-Control': 'no-cache, no-transform',
      'Connection':    'keep-alive',
      'X-Accel-Buffering': 'no',    // Disable nginx buffering
    },
  });
}

// ─── Mock data ────────────────────────────────────────────────────────────────
const MOCK_CLUSTERS = [
  { id: 'us-east-1', region: 'us-east-1', label: 'US East', type: 'cluster',
    cpu: 42, memory: 61, activeWorkflows: 284, maxCapacity: 500, healthy: true,
    position: { x: 200, y: 300 } },
  { id: 'eu-west-1', region: 'eu-west-1', label: 'EU West', type: 'cluster',
    cpu: 31, memory: 48, activeWorkflows: 192, maxCapacity: 500, healthy: true,
    position: { x: 600, y: 200 } },
  { id: 'ap-east-1', region: 'ap-east-1', label: 'AP East', type: 'cluster',
    cpu: 55, memory: 70, activeWorkflows: 341, maxCapacity: 500, healthy: true,
    position: { x: 1000, y: 300 } },
  { id: 'nats-us-east', region: 'us-east-1', label: 'NATS US-E', type: 'nats',
    healthy: true, position: { x: 200, y: 500 } },
  { id: 'nats-eu-west', region: 'eu-west-1', label: 'NATS EU-W', type: 'nats',
    healthy: true, position: { x: 600, y: 500 } },
  { id: 'nats-ap-east', region: 'ap-east-1', label: 'NATS AP-E', type: 'nats',
    healthy: true, position: { x: 1000, y: 500 } },
];

function generateMockUpdate() {
  const cluster = MOCK_CLUSTERS[Math.floor(Math.random() * 3)];
  return {
    cluster_id: cluster.id,
    region: cluster.region,
    cpu: Math.min(95, Math.max(10, (cluster.cpu as number) + (Math.random() - 0.5) * 10)),
    memory: Math.min(90, Math.max(20, (cluster.memory as number) + (Math.random() - 0.5) * 5)),
    activeWorkflows: Math.max(0, (cluster.activeWorkflows as number) + Math.floor((Math.random() - 0.5) * 20)),
    latency_ms: Math.random() * 50 + 10,
    timestamp: Date.now(),
  };
}
