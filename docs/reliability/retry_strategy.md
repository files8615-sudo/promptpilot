**Retry Strategy**

Policy:
- Each job carries a `retry_count` field. On failure the manager increments this.
- For `retry_count <= MAX_RETRIES` the job is re-enqueued to the same partition with updated `enqueued_at` and exponential backoff applied by the worker (simple requeue delay in this iteration).
- When `retry_count > MAX_RETRIES` the job is moved to DLQ `queue:dlq:prompt_jobs` and a per-tenant poison counter is incremented.

Backoff:
- Exponential backoff formula: backoff = base * (2 ** retry_count) seconds (base tunable). Implemented as requeue timing or external scheduler in next iteration.

Observability:
- Metrics: `queue:metrics` tracks processed, errors, timeouts, enqueued, expired, and per-partition enqueued counts.
