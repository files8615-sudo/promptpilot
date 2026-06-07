# Workflow Replay Model & Bounded Autonomy

This document describes how execution states are preserved and how the autonomous system defers to humans when bounds are exceeded.

## 1. Checkpoint System (`checkpoint.py`)

To achieve deterministic replay, the orchestrator snapshots the shared state memory at every DAG node boundary.
- Snapshots are assigned a version ID (`v_timestamp`).
- A hybrid persistence model is recommended:
  - **Redis (In-Memory):** Used for active workflows requiring ultra-low latency snapshot/restore.
  - **CockroachDB (Disk):** Checkpoints are asynchronously persisted to the database for long-term lineage tracking.

If a complex, 50-node agent workflow fails at Node 49, operators can load `v_Node48` and replay just the failing node with modified prompts or parameters, rather than restarting the entire workflow.

## 2. Human Approval Escalation (`escalation.py`)

AI Autonomy is strictly bounded by the Enterprise Policy Engine.
- Before a critical DAG node executes (e.g., executing a bank transfer, dropping a database), the `HumanEscalationManager` queries the Policy AST.
- If the policy requires human approval (e.g. `require if context.risk == "high"`), the orchestrator pauses execution.
- A webhook is dispatched to an operations channel (e.g., Slack, PagerDuty, or the Tenant Operations Dashboard).
- The DAG remains in a `PAUSED` state until a human operator sends an approval token, at which point the execution resumes from the exact checkpoint.
