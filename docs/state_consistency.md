# Distributed State Consistency Matrix

This document outlines the explicit ownership, persistence, TTLs, and recovery mechanisms for all distributed state across the platform.

> [!WARNING]
> **State Mutations**: Never mutate state outside of its explicit Owner Service. Doing so will result in cache desynchronization, replay nondeterminism, and unpredictable failover behavior.

## Core State Matrix

| State Identifier | Owner Service | Persistence Layer | TTL / Lifetime | Recovery Mechanism |
|------------------|---------------|-------------------|----------------|--------------------|
| `provider_freeze`| Failover Engine | Redis (Hash) | 5 minutes | Auto-probe background loop |
| `escalation_budget`| Billing Layer | Postgres (`org_spend_tracking`) | Permanent | Durable DB transactions |
| `eqs_windows` | Runtime Evaluator | Redis / In-Memory | 24 hours | Recompute from telemetry warehouse |
| `feature_flags` | Config Governance | Postgres (`feature_flags`) | Permanent | Durable DB transactions |
| `routing_fsm` | Routing Engine | Stateless | N/A (Request scoped)| Request failure retry |
| `cache_invalidation`| Config Governance | Redis PubSub | N/A (Event-driven) | Background reconciliation sync |

## Race Condition Protections
- **Billing**: Handled exclusively via Redis `INCRBYFLOAT` within atomic Lua scripts (`budget_gate.lua`).
- **Failover**: State transitions (`CLOSED` -> `OPEN`) use optimistic locking via Redis `WATCH`.
- **Configs**: Active configurations are cryptographically signed. Stale instances attempting to apply invalid configs will hard-fail the request rather than serve corrupted traffic.
