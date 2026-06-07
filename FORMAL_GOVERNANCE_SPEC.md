# Formal Governance Specification

## AI Runtime Governance Platform — Policy Safety Invariants and Proof System

> **Version:** 1.0  
> **Status:** Production Reference  
> **Verification Method:** Constraint-Propagation + Runtime Invariant Checking

---

## Overview

The governance engine provides two complementary verification layers:

1. **Static verification** — Runs at policy compilation time. Detects conflicts, dead rules, escalation cycles, and token budget inconsistencies before any policy enters production.

2. **Runtime verification** — Runs at every policy evaluation. Enforces 5 core safety invariants that must hold for any execution to proceed.

All verification results are codified into cryptographically-signed `GovernanceProof` objects that form an immutable audit chain.

---

## Part I — Static Verification (Constraint Propagation)

### 1.1 Algorithm

The `StaticAnalyzer` uses constraint propagation (arc consistency, AC-3 inspired) to detect policy conflicts without an external SMT solver.

**Input:** A set of policy rules  
**Output:** Constraint conflict report + analysis metadata

```
For each pair of rules (R_i, R_j):
  IF actions conflict (ALLOW ↔ DENY on same action/tenant):
    Add constraint C(R_i, R_j) = CONFLICT
    Propagate: mark all rules that depend on R_i or R_j as potentially conflicted
  IF escalation_required=True AND no escalation policy exists:
    Mark R_i as DANGLING_ESCALATION
  IF token_budget(R_i) > token_budget(R_j) AND both target same tenant:
    Add constraint C(R_i, R_j) = TOKEN_BUDGET_CONFLICT
```

**Complexity:** O(N²) for N rules — acceptable for policy sets up to ~10,000 rules. For larger sets, use the sharded compilation mode (policies partitioned by tenant).

### 1.2 Conflict Types

| Code | Description | Severity |
|---|---|---|
| `ALLOW_DENY_CONFLICT` | Two rules allow and deny the same action | HIGH |
| `TOKEN_BUDGET_CONFLICT` | Budget constraints are mutually inconsistent | MEDIUM |
| `DANGLING_ESCALATION` | Rule requires escalation but no handler exists | HIGH |
| `UNREACHABLE_RULE` | Rule can never fire (subsumed by higher-priority rule) | LOW |
| `CIRCULAR_ESCALATION` | Escalation chain forms a cycle | CRITICAL |

---

## Part II — Runtime Safety Invariants

### Invariant I1: NO_INFINITE_LOOP

**Formal statement:**  
For any policy evaluation E on workflow W: max_retries(W) ≤ MAX_RETRIES_HARD_LIMIT (default: 100)

**Rationale:** Unbounded retry loops can exhaust token budgets and starve other tenants. The hard limit enforces termination.

**Enforcement:** Checked before any node execution. If violated → `CRITICAL` status, halt workflow immediately.

**Violation criteria:**  
`context.max_retries is not None AND context.max_retries > MAX_RETRIES_HARD_LIMIT`

---

### Invariant I2: TOKEN_BUDGET_SANE

**Formal statement:**  
For any workflow W with token budget B: 0 < B ≤ MAX_TOKEN_BUDGET_HARD_LIMIT (default: 10,000,000)

**Rationale:** A zero or negative budget would allow infinite free execution. An astronomically large budget is likely a configuration error that would bankrupt a tenant.

**Enforcement:** Checked at workflow admission. If violated → `CRITICAL` status, reject workflow.

**Violation criteria:**  
`token_budget ≤ 0 OR token_budget > 10_000_000`

---

### Invariant I3: DENY_ALWAYS_SAFE

**Formal statement:**  
A `DENY` decision is always a safe terminal action. No rule may override a `DENY` that was issued by a higher-scope rule without explicit escalation approval.

**Rationale:** Ensures the governance system can never be silently bypassed. A tenant-level DENY cannot be overridden by a rule-level ALLOW without going through the quorum escalation path.

**Enforcement:** Checked after conflict resolution. If a DENY was overridden without escalation evidence → `CRITICAL` violation.

**Violation criteria:**  
`effective_action == ALLOW AND original_action == DENY AND escalation_proof is None`

---

### Invariant I4: MAX_RETRIES_BOUNDED

**Formal statement:**  
All retry configurations in the system must be finite and reasonable: retries ≤ REASONABLE_RETRY_LIMIT (default: 10).

**Rationale:** While I1 catches values above 100, this invariant catches configurations that are technically valid but operationally undesirable (e.g., 50 retries for an LLM call).

**Enforcement:** Warning-level check. Does not halt execution but emits a metric and logs a WARNING.

---

### Invariant I5: PROVIDER_FALLBACK_VALID

**Formal statement:**  
For any primary provider P specified in a workflow, at least one fallback provider F must exist in the model gateway configuration such that F ≠ P.

**Rationale:** Single-provider workflows have no resilience to provider outages. The governance system enforces that all workflows have a viable fallback routing option.

**Enforcement:** Warning-level check. Does not halt but downgrades workflow SLA and alerts the tenant.

---

## Part III — Conflict Resolution Precedence

When two policies conflict, the `ConflictResolver` applies the following precedence order (highest wins):

| Priority | Rule | Description |
|---|---|---|
| 1 | Explicit escalation | A rule with an active quorum approval proof wins unconditionally |
| 2 | Scope specificity | tenant-level > role-level > global |
| 3 | Rule specificity | More specific conditions win (more constraint fields) |
| 4 | Recency | More recently compiled rule wins |
| 5 | Lexicographic | Deterministic tiebreaker by policy ID |

The conflict resolution decision is always recorded in the `GovernanceProof`.

---

## Part IV — GovernanceProof (JSON-LD Schema)

Every policy evaluation produces a `GovernanceProof` record:

```json
{
  "@context": "https://ai-runtime.io/governance/v1",
  "@type": "GovernanceProof",
  "proof_id": "uuid-v4",
  "tenant_id": "tenant-alpha",
  "policy_id": "policy-xyz",
  "workflow_id": "wf-abc123",
  "decision": "ALLOW",
  "decision_basis": "rule:rate-limit-v2 (precedence: scope_specificity)",
  "invariants_checked": ["I1", "I2", "I3", "I4", "I5"],
  "invariants_violated": [],
  "conflicts_detected": 0,
  "conflicts_resolved": 0,
  "escalation_required": false,
  "escalation_proof": null,
  "proof_hash": "sha256:abc...",
  "issued_at": "2026-05-21T08:00:00Z",
  "expires_at": "2026-05-22T08:00:00Z",
  "issuer": "policy-engine/us-east-1",
  "signature": {
    "algorithm": "HMAC-SHA256",
    "key_id": "tenant-alpha-key-v3",
    "value": "base64-encoded-hmac"
  },
  "attestation_chain": [
    "proof_id_of_previous_evaluation"
  ]
}
```

### Proof Chain

Each proof references its predecessor's `proof_id`, forming an immutable chain:

```
P1 → P2 → P3 → ... → Pn
```

This chain enables:
- Retroactive audit of any decision
- Detection of unauthorized proof gaps
- Cross-region proof synchronization verification

---

## Part V — Escalation Protocol

When a policy conflict cannot be resolved locally, or when `escalation_required=True`:

```
1. PolicyEngine detects conflict requiring escalation
2. Emits EscalationRequest to QuorumCoordinator
3. QuorumCoordinator proposes to all regions:
     Subject: quorum.propose.{proposal_id}
4. Each region votes: APPROVE or REJECT
5. If votes_for >= ceil(N/2)+1:
     Decision: APPROVE
     EscalationProof issued, attached to GovernanceProof
6. If timeout (5s default) or majority REJECT:
     Decision: REJECT (fail-safe)
7. Escalation outcome recorded in WAL for permanent audit
```

---

## Part VI — Verification Guarantees

| Property | Guarantee | Mechanism |
|---|---|---|
| Completeness | All policies verified before production | Static analyzer gates compilation |
| Soundness | No false approvals under invariant violations | Runtime invariant checker |
| Non-repudiation | All decisions signed and chainable | HMAC-SHA256 proof chain |
| Tamper detection | Any altered proof invalidates signature | HMAC verification on read |
| Liveness | Escalation timeout never blocks execution forever | 5s timeout → reject (safe) |
| Availability | Governance fails open in dev, fails safe in prod | `ENV=production` flag |
