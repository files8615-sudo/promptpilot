import ws from 'k6/ws';
import { check, sleep } from 'k6';
import { Trend, Rate } from 'k6/metrics';

export const options = {
  scenarios: {
    websocket_storm: {
      executor: 'constant-vus',
      vus: 10000,           // 10,000 concurrent websocket connections
      duration: '3m',
    },
  },
  thresholds: {
    ws_session_duration: ['p(95)<180000'], // Should stay connected for full 3m
    ws_errors: ['rate<0.01'],              // < 1% connection drops
  }
};

const wsLatency = new Trend('ws_message_latency');
const wsErrors = new Rate('ws_errors');

export default function () {
  const BASE_URL = __ENV.WS_URL || 'ws://127.0.0.1:8000';
  
  const res = ws.connect(`${BASE_URL}/ws/command-center/telemetry`, function (socket) {
    socket.on('open', () => {
      // Connection opened successfully
    });

    socket.on('message', (msg) => {
      const data = JSON.parse(msg);
      check(data, {
        'has p99 latency': (d) => d.p99_latency_ms !== undefined,
        'has active workers': (d) => d.active_workers !== undefined,
      });
      wsLatency.add(socket.ping()); // Measure WS RTT
    });

    socket.on('close', () => {
      // Expected close
    });

    socket.on('error', (e) => {
      if (e.error() !== 'websocket: close 1006 (abnormal closure)') {
        wsErrors.add(1);
      }
    });

    socket.setTimeout(function () {
      socket.close();
    }, 180000); // 3 minutes
  });

  check(res, { 'status is 101': (r) => r && r.status === 101 });
}
