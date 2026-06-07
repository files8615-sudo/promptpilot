# Queue & Async Topology

## Redis Streams Topology
- **Stream**: `telemetry_stream`
- **Consumer Group**: `ledger_workers`
- **Semantics**: At-least-once delivery.
- **Deduplication**: PostgreSQL `request_id` acts as the idempotency key during `INSERT ON CONFLICT DO NOTHING`.

## Dead Letter Queues (DLQ)
- **Trigger**: Worker fails to process a payload 3 times (e.g., schema mismatch).
- **Action**: Message moved to `telemetry_dlq`.
- **Manual Recovery**: SRE inspects DLQ, modifies schema, and replays via administrative script.

## Backpressure Handling
- If `XPENDING` count grows beyond threshold, horizontal pod autoscaler (HPA) spins up more worker pods to increase consumption rate.
- If Redis memory reaches 90%, stream maxlen trims oldest records (Data loss risk, but prevents infra crash).