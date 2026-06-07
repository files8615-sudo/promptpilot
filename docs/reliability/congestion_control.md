**Congestion-Control Model**

Adaptive throttling:

Backpressure propagation:
 When aggregated queue depth exceeds configured thresholds, a `backpressure:global` key is set (TTL-based) to signal upstream clients and gateways to reduce send rate. The `QueueManager.submit()` surfaces this as `backpressure=True` and a `retry_after` hint so callers or API layers can return HTTP 429/202 accordingly.

Implementation details:
- `BACKPRESSURE_HIGH_WATERMARK` / `BACKPRESSURE_LOW_WATERMARK` control hysteresis.
- Worker loop evaluates depth and sets `backpressure:global` with TTL `BACKPRESSURE_TTL` when high watermark crossed; clears when below low watermark.
- Metrics key `queue:metrics` contains `backpressure_active` field for observability.
Future improvements:
- Implement token-bucket per-tenant in Redis for smooth rate control.
