# Telemetry & Observability Schema

## 1. `routing_decision` Event
- **Producer**: `AIRoutingEconomicsEngine`
- **Consumer**: ClickHouse ingestion pipeline & `AnalyticsDashboard.jsx` (via WebSockets).
- **Persistence**: 90-day hot storage, 3-year cold storage (S3).
- **Business Usage**: Populates the "Efficiency Tax" ROI dashboard proving savings to enterprise clients.
- **Payload**:
```json
{
  "event_type": "routing_decision",
  "request_id": "uuid",
  "tenant_id": "uuid",
  "selected_provider": "anthropic",
  "model": "claude-3.5-sonnet",
  "cache_status": "MISS",
  "compression_saved_tokens": 10420,
  "cost_saved_usd": 0.031,
  "latency_ms": 1800,
  "margin_pct": 42.5
}
```

## Metrics Cardinality Risks
- High cardinality risk on `request_id` if used as a Prometheus label. `request_id` MUST ONLY be logged, never used as a metric tag. Prometheus labels are strictly limited to `provider`, `model`, `tier`, and `degraded`.