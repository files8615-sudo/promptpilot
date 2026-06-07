Redis Streams Prototype
=======================

Overview
--------
This document describes the prototype Redis Streams queue manager added in `services/queue_manager_streams.py` and provides guidance for migrating from list-based queues to Redis Streams.

Why Redis Streams
-----------------
- Consumer groups provide per-consumer pending-entry tracking, pending claims, and more robust delivery guarantees than lists.
- Streams reduce global list contention by using append-only log semantics and consumer groups.

Prototype highlights
-------------------
- `enqueue(payload)` — adds jobs to the stream using `XADD`.
- `ensure_group(redis)` — creates the consumer group if missing.
- `worker_loop(process_fn=...)` — a minimal consumer loop using `XREADGROUP` that acknowledges (`XACK`) on success, and moves failed messages to a DLQ stream.

Migration notes
---------------
1. Run both systems side-by-side in a migration window. New jobs can be written to both list-based and stream-based queues.
2. Start consumers that read from the stream group while existing list-based workers continue processing until drained.
3. Implement a replayer tool that reads list entries and `XADD` them into the stream for any remaining backlog.
4. Monitor `XPENDING` and consumer lag via `XLEN`, `XPENDING`, and `XRANGE`.

Operational concerns
--------------------
- Backups: Streams are heavier on memory; tune `maxmemory` and eviction policies accordingly.
- Retention: Use `XTRIM` or stream maxlen to bound storage.
- DLQ handling: The prototype uses a separate DLQ stream; add operator tooling to inspect and requeue if appropriate.

Next steps for production hardening
---------------------------------
1. Add exponential backoff and visibility timeout semantics via `XPENDING` and `XCLAIM` flows.
2. Integrate tracing/lineage fields in stream entries (trace_id, parent_id, tenant_id).
3. Implement idempotency keys to avoid duplicate processing on re-delivery.
4. Add metrics for pending counts, lag, and consumer throughput.
