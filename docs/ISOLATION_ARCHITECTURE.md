**Isolation Architecture for Tenant-Isolated SaaS Platform**

Summary
-------
- Purpose: Provide a practical design and implementation plan to ensure strong tenant isolation across Redis, WebSockets, queues, telemetry, vector memory, encryption, RBAC, execution contexts and observability partitioning.

1) Isolation Architecture (high level)
-------------------------------------
- Namespace-based isolation: all shared stores (Redis, streams, DLQs, vector stores) are namespaced per-tenant using a stable, non-PII prefix (HMAC-derived short prefix) so raw tenant identifiers are not present in keys.
- Logical tenancy registry: active tenants are tracked in a small Redis set `tenants:active` for worker discovery; long-lived tenant metadata stored in a secure config database.
- Data-plane isolation: per-tenant Redis keys, per-tenant WebSocket channel mappings, and per-tenant vector index/namespace.
- Control-plane isolation: RBAC enforced via JWT/API-key verification to resolve server-verified tenant context and attached to `request.state.tenant_id`.

2) Tenant Trust Boundaries
--------------------------
- Client boundary: client-held credentials (API keys / JWT) are verified server-side. Never trust `X-Tenant-ID` alone; use it only for convenience when verified.
- Service boundary: background workers and services operate with tenant context derived from verified tokens or server-side mappings. Workers support tenant-scoped queues and DLQs.
- Data boundary: every storage object (Redis key, stream, file path, vector namespace) is prefixed with `tenant:<hmac>` to prevent accidental cross-tenant reads.

3) Namespace Topology
---------------------
- Tenant prefix: `tenant:<hmac8>` where `<hmac8>` is a truncated HMAC-SHA256 of the tenant id.
- Redis keys (examples):
  - Queues: `tenant:<hmac8>:queue:prompt_jobs:part0`
  - DLQ: `tenant:<hmac8>:queue:dlq:prompt_jobs`
  - Vector store namespace: `tenant:<hmac8>:vectors:<index>`
  - Poison counters: `tenant:<hmac8>:poison:tenant:<id>`
  - Active-tenants registry: `tenants:active` (contains raw tenant identifiers for workers only; consider restricting access)

4) Implementation Notes (what changed)
--------------------------------------
- `services/tenancy.py`: helpers to compute opaque tenant prefixes and safe telemetry labels.
- `services/tenant_crypto.py`: minimal per-tenant envelope encryption helper (Fernet) — replace with KMS in prod.
- `services/queue_manager.py`: enqueue/dequeue and delayed requeue updated to use tenant-scoped keys and to record `tenants:active` on enqueue.
- `services/websocket_manager.py`: connections partitioned by tenant; `broadcast` and `send_to` accept `tenant_id` to confine messages.
- `middleware/tenant_rbac.py`: FastAPI middleware that resolves server-verified tenant from token/API-key and attaches it to `request.state.tenant_id`, blocking mismatched `X-Tenant-ID` headers.

5) Attack-surface Analysis
--------------------------
- Key leakage via logs: avoid logging raw tenant identifiers; use `tenant_prefix` and safe labels.
- High-cardinality telemetry: do not include raw tenant ids as Prometheus labels. Use `safe_tenant_label` (short hash) or tenant buckets.
- Cross-tenant read via Redis keys: prevent by namespacing keys and restricting Redis ACLs to enforce patterns per service role.
- Capability token misuse: ensure capability tokens are short-lived and tied to tenant claims; verify server-side mapping for API keys.
- Worker misconfiguration: ensure workers are multi-tenant aware and do not consume global lists that contain tenant data without checks.

6) Compliance Isolation Model
-----------------------------
- Data residency: per-tenant key namespace supports selective export or deletion (TTL and explicit purge).
- Access controls: enforce RBAC at ingress via `middleware/tenant_rbac.py` and audit all cross-tenant admin operations.
- Encryption: tenant-scoped encryption keys (KMS-backed in prod) used for sensitive artifacts (vector embeddings, PII in traces). Rotate keys via KMS.
- Logging and telemetry: redact PII and use opaque tenant labels for dashboards; restrict access to raw tracing/lineage stores to compliance roles.

7) Operational Recommendations
------------------------------
- Use Redis ACLs and separate Redis instances for high-value tenants (optional) — mixed tenancy with ACLs for smaller tenants.
- Sample rate limits and resource caps per-tenant: enforce via tenant-scoped counters in Redis and circuit-breakers.
- Regularly run tenant isolation integration tests that attempt cross-tenant reads and ensure they fail.

8) Next Steps
-------------
- Replace `tenant_crypto` env-key mechanism with KMS-backed key retrieval.
- Add CI tests that assert isolation invariants (no cross-tenant reads, telemetry labels safe).
- Consider per-tenant observability sinks for large customers (route traces/metrics to tenant-specific backends).

Contact
-------
For implementation help and rollout plans, request incremental migration steps (schema migration, key rotation, canary tenants).
