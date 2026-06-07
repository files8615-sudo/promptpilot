Telemetry Deliverables
======================

This document summarizes the telemetry design, trace hierarchy, event correlation model, Grafana dashboard blueprint, replay architecture, and operational intelligence workflows implemented.

1. Telemetry Schema
- Traces: W3C Trace Context (traceparent / baggage). Each request, WebSocket session, queue job, and provider call carries `trace_id` and optional `parent_id`.
- Span attributes (standardized):
  - `tenant.id`, `org.id`, `user.id`
  - `request.id` (business UUID, log-only)
  - `job.id`, `job.retry_count`, `job.partition`
  - `llm.provider`, `llm.model`, `llm.routing_mode`, `llm.prompt_tokens`, `llm.latency_ms`
  - `messaging.system` (redis), `messaging.destination`, `messaging.operation`
  - `ws.client_id`, `ws.event`, `ws.latency_ms`
- Metrics (OTel Meter):
  - `queue_depth` (per-partition)
  - `queue_active_requests`
  - `llm_provider_latency_ms` (histogram by provider/model)
  - `llm_routing_decisions_total` (counter)
  - `redis_dlq_events_total`
  - `websocket_events_total` (connect/disconnect/message_tx/message_rx)
  - `ai_behavior_events_total`, `ai_behavior_quality_score`, `ai_policy_violations_total`
  - `ai_anomaly_score`, `ai_anomaly_events_total`, `execution_lineage_events_total`

2. Trace Hierarchy
- root: `http.request` or `ws.connect`
  - `api.request.handler` (API route)
    - `queue.enqueue` OR `queue.process.inline`
      - `queue.process.queued` (background worker)
        - `llm.routing` (selection logic)
          - `llm.provider.<provider>` (CLIENT span for provider call)
            - `provider.response.processing` (internal span)
    - `gov.policy.evaluate` (when governance evaluated)
- WebSocket flows: `ws.connect` -> `ws.receive` / `ws.send` spans attached to same trace

3. Event Correlation Model
- Primary correlation key: W3C `trace_id` (do not use as Prometheus label)
- Secondary keys in logs/events: `request.id`, `job.id`, `tenant.id`, `user.id`
- Baggage: lightweight fields (e.g., `tenant.id`, `org.id`) propagated via OTel baggage for filtering in tracing UI
- Long-lived lineage: `execution_lineage` events stored in ClickHouse with fields `(trace_id, job_id, parent_id, timestamp, event_type, payload_json)`

4. Grafana Dashboard Design (High-level panels)
- RED/USE Overview (top row)
  - Request Rate (r/s), Error Rate (%), Duration (p50/p95) — grouped by API service
  - WebSocket connections (active), reconnect rate, message drop rate
- Queue Health
  - Queue depth per partition (timeseries)
  - Active workers / backlog per worker (gauge)
  - DLQ events (count, recent samples)
  - Retry heatmap (tenant × retry_count)
- LLM Provider Efficiency
  - Provider call latency histogram by provider/model
  - Routing decision heatmap (selected provider vs candidate cost/latency)
  - Cost-saved ROI panel (sum of cost_saved_usd by time window)
- Execution Lineage / Trace Search
  - Search by `request.id` / `job.id` → link to tracing UI (Tempo/Jaeger)
  - Recent slow traces list (p95 > threshold)
- Anomaly Detection & Alerts
  - Auto anomaly panel (z-score over queue, routing, websocket, feedback, drift)
  - Alert rules: queue_depth high, dlq spike, provider error surge, ws reconnect storm, anomaly score high

5. Replay Architecture
- Execution lineage events stored in ClickHouse (low-latency) with full JSON payloads.
- Replayer service (`scripts/replay_list_to_stream.py` extended) reads lineage for a time window, deduplicates by `idempotency_key`, and re-injects into Streams with preserved trace context (`traceparent` in payload headers and `trace_id` field). Replay runs in dry-run mode first and requires operator approval to proceed.
- Each replayed message annotated with `replay.origin`, `replay.timestamp`, and links back to original `trace_id`.

6. AI Behavior Analytics
- Events captured: `routing_decision`, `inference_request`, `inference_response`, `user_feedback`, `policy_violation`.
- Aggregation pipeline: Redis Streams / ClickHouse-compatible lineage events → Grafana/Metabase dashboards.
- Derived metrics: hallucination_rate (from feedback), prompt_efficiency (tokens → score), user_satisfaction (feedback sentiment).

7. Operational Intelligence Workflows
- Incident Triage: alert → run trace search (by time range) → fetch execution lineage → identify failing provider or tenant → initiate mitigation (drain, blacklist provider, scale workers).
- Auto-remediation: predefined playbooks available as runbooks triggered from Grafana alert (e.g., increase worker replicas, toggle routing mode to safe provider).
- Forensics: attach attestation records (governance) to trace IDs to show approval decisions and who approved them.

8. Next Steps (implementation)
- Instrument provider routing and LLM call sites with `observability.instruments.provider_span` (planned).
- Add lineage event writer to central `services.telemetry_lineage` to persist `execution_lineage` into ClickHouse.
- Implement anomaly detection job that samples queue/routing/websocket/feedback signals and emits alerts to Prometheus Alertmanager / Slack.

Files changed:
- services/queue_manager.py: added spans and DLQ events
- services/queue_manager_streams.py: added stream spans and DLQ events
- services/websocket_manager.py: instrumented ws lifecycle and sends

If you want, I can now instrument provider routing and the main LLM call sites, and add a small `services/telemetry_lineage.py` writer to persist lineage events. Which should I do next?
