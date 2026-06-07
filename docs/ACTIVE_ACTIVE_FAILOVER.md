# Active-Active Regional Failover Workflows

This document outlines the execution failover orchestration strategy for the Globally Distributed AI Runtime across regional boundaries.

## Target State
The AI Runtime operates in an **Active-Active** topology between `us-east` and `us-west`. Both regions actively ingest requests, execute LLM workloads, and synchronize execution states.

## 1. Traffic Ingress & Execution Affinity
By default, the global Load Balancer (via Anycast IP or Route53 Latency routing) routes user traffic to the geographically nearest region. 
- **Istio Locality Load Balancing:** `DestinationRules` enforce that the `api-gateway` communicates with the `llm-worker` in the *same* availability zone or region (`us-east/*` -> `us-east/*`).

## 2. Queue Federation & Overload Resiliency
If a massive traffic spike causes `us-east` workers to fall behind, the federated queue system kicks in:
- **Kafka MirrorMaker2** continuously replicates the `execution-jobs` topic between `us-east` and `us-west`.
- If the `us-east` worker pool is saturated (detected via queue depth metrics), the `Execution Placement Engine` starts publishing jobs to the `execution-jobs-federated` topic.
- `us-west` workers automatically consume off the federated topic, acting as an overflow valve, providing **autonomous workload balancing**.

## 3. Hard Regional Failure (Region Outage)
If an entire region (e.g., `us-east`) experiences an outage (Datacenter failure, Provider failure):
1. **Global Routing Shift:** External health checks fail; DNS / Global Load Balancer routes 100% of traffic to `us-west`.
2. **State Recovery:** `us-west` CockroachDB nodes assume leadership for the data ranges.
3. **Queue Checkpoints:** Kafka MirrorMaker2 ensures that the consumer offsets for `worker-group` in `us-west` match the last processed jobs from `us-east`. `us-west` picks up exactly where `us-east` left off without double-executing prompts.

## 4. Multi-Region Consistency
- **Distributed Locking:** The `governance-service` relies on CockroachDB's distributed serializable transactions.
- A lock acquired for user quota in `us-east` is strongly consistent across regions, meaning a user cannot double-spend quotas by sending simultaneous requests to both regions.
