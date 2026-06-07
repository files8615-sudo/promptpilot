# Multi-Region Architecture & Disaster Recovery

## 1. Overview
The platform operates in an Active-Active multi-region topology (e.g., `us-east-1`, `eu-central-1`). This ensures sub-50ms regional latency, strict data residency compliance (GDPR), and survivability against entire AZ or Regional drops.

## 2. Stateless Core
The `Routing Engine` and `Workflow Executor` are strictly stateless. Any region can pick up and execute a workflow graph or route a prompt if it has access to the underlying state store.

## 3. Global State Synchronization
We utilize **Global Datastores** with specific consistency guarantees:
- **Configurations**: Replicated globally via Postgres Logical Replication. Strongly consistent during config rollouts.
- **Billing Ledger**: Replicated asynchronously via Redis Streams (`stream:billing:global_sync`). Uses CRDT-like eventually consistent counters to prevent double-spending without introducing synchronous cross-region latency blocks.
- **Failover State**: Circuit breakers are strictly **LOCAL** to the region. If `us-east-1` loses connectivity to OpenAI, `eu-central-1` may still route to OpenAI successfully. 

## 4. Disaster Recovery (DR)
If `eu-central-1` goes completely offline:
1. Global DNS (Route53/Cloudflare) shifts traffic to `us-east-1`.
2. `us-east-1` reads the last known workflow checkpoints and resumes executing EU workflows.
3. EU tenants experience a slight latency penalty, but zero dropped prompts.
