**Queue Topology**

Overview:
- Partitioned Redis lists: `queue:prompt_jobs:part0..N-1` to reduce per-key contention.
- Per-partition DLQ: global DLQ `queue:dlq:prompt_jobs` collects poison messages.
- Worker pool: multiple workers drain across partitions; workers register heartbeat keys `workers:<id>` for autoscaler discovery.
- Per-tenant keys: `tenant:cap:<tenant_id>` for per-tenant concurrency caps and `tenant:poisoned:<tenant_id>` to mark problematic tenants.

Behaviour:
- Producers choose partition based on `hash(tenant_id) % PARTITION_COUNT` ensuring tenant affinity.
- Consumers block on multiple partition keys (BRPOP) to balance load and avoid head-of-line blocking.
