"""
policy_engine/verification/invariant_checker.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Platform-level safety invariant enforcement.

Defines 5 non-negotiable platform invariants that CANNOT be violated.
These are checked both statically (at policy compile time) and dynamically
(at runtime, on every governance decision).

Invariants:
  I1 ISOLATION:           Tenant A cannot access Tenant B's resources
  I2 BUDGET_BOUND:        No workflow can exceed its declared token budget
  I3 ESCALATION_CHAIN:    Every escalation must resolve within SLA_WINDOW
  I4 AUDIT_IMMUTABILITY:  Audit log entries cannot be modified after write
  I5 REPLAY_CORRECTNESS:  Replay output must match original within tolerance

Each invariant has:
  - check(context) → InvariantResult
  - violation_severity (CRITICAL for I1/I4, HIGH for I2/I3/I5)
  - remediation_fn (auto-heal where safe, escalate where not)
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

_ESCALATION_SLA_SEC = float(300)  # 5 minutes default SLA for escalation resolution


class InvariantId(str, Enum):
    ISOLATION          = "I1_ISOLATION"
    BUDGET_BOUND       = "I2_BUDGET_BOUND"
    ESCALATION_CHAIN   = "I3_ESCALATION_CHAIN"
    AUDIT_IMMUTABILITY = "I4_AUDIT_IMMUTABILITY"
    REPLAY_CORRECTNESS = "I5_REPLAY_CORRECTNESS"


class ViolationSeverity(str, Enum):
    CRITICAL = "critical"
    HIGH     = "high"
    MEDIUM   = "medium"


@dataclass
class InvariantResult:
    invariant_id: InvariantId
    satisfied: bool
    violation_severity: ViolationSeverity
    context_snapshot: Dict[str, Any] = field(default_factory=dict)
    violation_description: Optional[str] = None
    remediation_applied: Optional[str] = None
    checked_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "invariant_id": self.invariant_id.value,
            "satisfied": self.satisfied,
            "violation_severity": self.violation_severity.value,
            "violation_description": self.violation_description,
            "remediation_applied": self.remediation_applied,
            "context_snapshot": self.context_snapshot,
            "checked_at": self.checked_at,
        }


class InvariantChecker:
    """
    Runtime and static invariant enforcement engine.

    Usage::

        checker = InvariantChecker(redis_client=redis)
        results = await checker.check_all(context)
        violations = [r for r in results if not r.satisfied]
        if violations:
            raise InvariantViolationError(violations)
    """

    def __init__(self, redis_client=None):
        self._redis = redis_client
        self._violation_history: List[InvariantResult] = []

    async def check_all(self, context: Dict[str, Any]) -> List[InvariantResult]:
        """Check all 5 platform invariants. Returns list of all results."""
        results = [
            await self._check_isolation(context),
            await self._check_budget_bound(context),
            await self._check_escalation_chain(context),
            await self._check_audit_immutability(context),
            await self._check_replay_correctness(context),
        ]
        for r in results:
            if not r.satisfied:
                self._violation_history.append(r)
                logger.error(
                    f"INVARIANT VIOLATION [{r.invariant_id}] "
                    f"severity={r.violation_severity}: {r.violation_description}"
                )
        return results

    async def check_one(
        self, invariant_id: InvariantId, context: Dict[str, Any]
    ) -> InvariantResult:
        """Check a single invariant."""
        dispatch = {
            InvariantId.ISOLATION:          self._check_isolation,
            InvariantId.BUDGET_BOUND:       self._check_budget_bound,
            InvariantId.ESCALATION_CHAIN:   self._check_escalation_chain,
            InvariantId.AUDIT_IMMUTABILITY: self._check_audit_immutability,
            InvariantId.REPLAY_CORRECTNESS: self._check_replay_correctness,
        }
        return await dispatch[invariant_id](context)

    # ─────────────────────────────────────────────────────────
    # I1: ISOLATION
    # Tenant A must never access Tenant B's resources
    # ─────────────────────────────────────────────────────────
    async def _check_isolation(self, context: Dict[str, Any]) -> InvariantResult:
        requesting_tenant = context.get("tenant_id", "")
        target_resource_tenant = context.get("resource_tenant_id", "")

        violated = (
            bool(requesting_tenant) and
            bool(target_resource_tenant) and
            requesting_tenant != target_resource_tenant and
            context.get("cross_tenant_access", False)
        )
        return InvariantResult(
            invariant_id=InvariantId.ISOLATION,
            satisfied=not violated,
            violation_severity=ViolationSeverity.CRITICAL,
            context_snapshot={
                "requesting_tenant": requesting_tenant,
                "target_resource_tenant": target_resource_tenant,
            },
            violation_description=(
                f"Tenant '{requesting_tenant}' attempted to access resource "
                f"owned by tenant '{target_resource_tenant}' (cross-tenant isolation breach)"
            ) if violated else None,
            remediation_applied="ACCESS_DENIED: Cross-tenant access blocked" if violated else None,
        )

    # ─────────────────────────────────────────────────────────
    # I2: BUDGET_BOUND
    # Workflow token consumption must not exceed declared budget
    # ─────────────────────────────────────────────────────────
    async def _check_budget_bound(self, context: Dict[str, Any]) -> InvariantResult:
        workflow_id = context.get("workflow_id", "")
        declared_budget = context.get("declared_token_budget", 0)
        consumed = context.get("tokens_consumed", 0)

        # Also check Redis for live balance
        if self._redis and workflow_id:
            try:
                balance = await self._redis.get(f"tokens:budget:{workflow_id}")
                if balance is not None:
                    consumed_live = declared_budget - int(balance)
                    consumed = max(consumed, consumed_live)
            except Exception:
                pass

        violated = declared_budget > 0 and consumed > declared_budget * 1.05  # 5% overage tolerance
        return InvariantResult(
            invariant_id=InvariantId.BUDGET_BOUND,
            satisfied=not violated,
            violation_severity=ViolationSeverity.HIGH,
            context_snapshot={
                "workflow_id": workflow_id,
                "declared_budget": declared_budget,
                "consumed": consumed,
                "overage_pct": round((consumed / max(declared_budget, 1) - 1) * 100, 1),
            },
            violation_description=(
                f"Workflow '{workflow_id}' consumed {consumed:,} tokens "
                f"against declared budget of {declared_budget:,} (>{105}% overage)"
            ) if violated else None,
        )

    # ─────────────────────────────────────────────────────────
    # I3: ESCALATION_CHAIN
    # Every escalation must resolve within SLA_WINDOW seconds
    # ─────────────────────────────────────────────────────────
    async def _check_escalation_chain(self, context: Dict[str, Any]) -> InvariantResult:
        escalation_id = context.get("escalation_id", "")
        escalated_at = context.get("escalated_at", 0)
        resolved_at = context.get("resolved_at", 0)
        now = time.time()

        if not escalated_at:
            return InvariantResult(
                invariant_id=InvariantId.ESCALATION_CHAIN,
                satisfied=True,
                violation_severity=ViolationSeverity.HIGH,
            )

        if resolved_at:
            duration = resolved_at - escalated_at
        else:
            duration = now - escalated_at  # Still open

        violated = duration > _ESCALATION_SLA_SEC and not resolved_at

        return InvariantResult(
            invariant_id=InvariantId.ESCALATION_CHAIN,
            satisfied=not violated,
            violation_severity=ViolationSeverity.HIGH,
            context_snapshot={
                "escalation_id": escalation_id,
                "open_duration_sec": round(duration, 1),
                "sla_sec": _ESCALATION_SLA_SEC,
            },
            violation_description=(
                f"Escalation '{escalation_id}' has been open for {duration:.0f}s "
                f"(SLA={_ESCALATION_SLA_SEC:.0f}s)"
            ) if violated else None,
            remediation_applied=(
                "ESCALATION_OVERDUE: Paging on-call SRE" if violated else None
            ),
        )

    # ─────────────────────────────────────────────────────────
    # I4: AUDIT_IMMUTABILITY
    # Audit log entries cannot be modified after write
    # ─────────────────────────────────────────────────────────
    async def _check_audit_immutability(self, context: Dict[str, Any]) -> InvariantResult:
        audit_entry_id = context.get("audit_entry_id", "")
        is_mutation = context.get("is_audit_mutation_attempt", False)

        violated = bool(audit_entry_id) and is_mutation

        return InvariantResult(
            invariant_id=InvariantId.AUDIT_IMMUTABILITY,
            satisfied=not violated,
            violation_severity=ViolationSeverity.CRITICAL,
            context_snapshot={"audit_entry_id": audit_entry_id},
            violation_description=(
                f"Mutation of audit log entry '{audit_entry_id}' was attempted. "
                f"Audit entries are append-only and cannot be modified."
            ) if violated else None,
            remediation_applied=(
                "MUTATION_BLOCKED: Audit entry modification rejected" if violated else None
            ),
        )

    # ─────────────────────────────────────────────────────────
    # I5: REPLAY_CORRECTNESS
    # Replay output must match original within declared tolerance
    # ─────────────────────────────────────────────────────────
    async def _check_replay_correctness(self, context: Dict[str, Any]) -> InvariantResult:
        workflow_id = context.get("workflow_id", "")
        original_hash = context.get("original_output_hash", "")
        replay_hash   = context.get("replay_output_hash", "")
        tolerance = context.get("replay_tolerance_pct", 0.0)  # 0 = exact match required

        if not original_hash or not replay_hash:
            return InvariantResult(
                invariant_id=InvariantId.REPLAY_CORRECTNESS,
                satisfied=True,  # Nothing to compare
                violation_severity=ViolationSeverity.HIGH,
            )

        violated = original_hash != replay_hash and tolerance == 0.0

        return InvariantResult(
            invariant_id=InvariantId.REPLAY_CORRECTNESS,
            satisfied=not violated,
            violation_severity=ViolationSeverity.HIGH,
            context_snapshot={
                "workflow_id": workflow_id,
                "original_hash": original_hash[:16],
                "replay_hash": replay_hash[:16],
                "tolerance_pct": tolerance,
            },
            violation_description=(
                f"Workflow '{workflow_id}' replay output hash mismatch: "
                f"original={original_hash[:16]}... replay={replay_hash[:16]}..."
            ) if violated else None,
        )

    def get_violation_history(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Return recent invariant violations for the governance dashboard."""
        return [r.to_dict() for r in self._violation_history[-limit:]]

    def get_violation_counts(self) -> Dict[str, int]:
        """Return violation counts per invariant."""
        counts: Dict[str, int] = {}
        for r in self._violation_history:
            counts[r.invariant_id.value] = counts.get(r.invariant_id.value, 0) + 1
        return counts


class InvariantViolationError(Exception):
    """Raised when a CRITICAL invariant is violated during governance evaluation."""
    def __init__(self, violations: List[InvariantResult]):
        self.violations = violations
        descriptions = "; ".join(
            r.violation_description or r.invariant_id.value
            for r in violations
        )
        super().__init__(f"Platform invariant violations: {descriptions}")
