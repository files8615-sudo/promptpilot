"""
policy_engine/verification/conflict_resolver.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Policy conflict resolution engine.

When two or more policies produce conflicting outcomes for the same
evaluation context, this engine resolves the conflict using a structured
precedence hierarchy:

Precedence Rules (highest to lowest):
  1. EXPLICIT DENY: An explicit deny always wins over any allow
  2. TENANT-LEVEL: Tenant-scoped policies override organization-level policies
  3. SPECIFICITY:   More specific conditions win over more general ones
  4. TEMPORAL:      Newer policies win on tie (higher version number)
  5. EXPLICIT ALLOW: Default fallback when no deny matches

Resolution produces a ConflictResolutionReport with:
  - The winning policy
  - The justification chain
  - The losing policies and why they lost
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class PolicyScope(str, Enum):
    PLATFORM    = "platform"    # Broadest — org-wide rules
    ORGANIZATION = "organization"
    DEPARTMENT  = "department"
    TENANT      = "tenant"      # Narrowest — per-tenant rules
    WORKFLOW    = "workflow"    # Single workflow override


class ConflictOutcome(str, Enum):
    ALLOW = "allow"
    DENY  = "deny"


@dataclass
class PolicyCandidate:
    """A single policy and its outcome for a given evaluation context."""
    policy_id: str
    scope: PolicyScope
    version: int                  # Higher version = newer
    outcome: ConflictOutcome
    specificity: int              # Number of conditions (more = more specific)
    is_explicit_deny: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ConflictResolutionReport:
    """Result of the conflict resolution process."""
    winning_policy_id: str
    winning_outcome: ConflictOutcome
    justification: str                    # Human-readable explanation
    precedence_rule_applied: str          # e.g., "EXPLICIT_DENY", "SCOPE_PRIORITY"
    losing_policies: List[Dict[str, Any]] # [{policy_id, reason_lost}]
    conflict_count: int = 0
    resolved_at: float = field(default_factory=__import__("time").time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "winning_policy_id": self.winning_policy_id,
            "winning_outcome": self.winning_outcome.value,
            "justification": self.justification,
            "precedence_rule_applied": self.precedence_rule_applied,
            "losing_policies": self.losing_policies,
            "conflict_count": self.conflict_count,
            "resolved_at": self.resolved_at,
        }


# Scope priority map: lower number = higher priority
_SCOPE_PRIORITY: Dict[PolicyScope, int] = {
    PolicyScope.TENANT:       1,
    PolicyScope.WORKFLOW:     1,  # Same priority as TENANT; workflow wins by specificity
    PolicyScope.DEPARTMENT:   2,
    PolicyScope.ORGANIZATION: 3,
    PolicyScope.PLATFORM:     4,
}


class PolicyConflictResolver:
    """
    Resolves conflicts between multiple applicable policy outcomes.

    Usage::

        resolver = PolicyConflictResolver()
        candidates = [
            PolicyCandidate(policy_id="p1", scope=PolicyScope.TENANT,
                           version=2, outcome=ConflictOutcome.ALLOW, specificity=3),
            PolicyCandidate(policy_id="p2", scope=PolicyScope.ORGANIZATION,
                           version=5, outcome=ConflictOutcome.DENY, specificity=1,
                           is_explicit_deny=True),
        ]
        report = resolver.resolve(candidates)
        # → winning_outcome=DENY (explicit deny wins), justification=EXPLICIT_DENY
    """

    def resolve(self, candidates: List[PolicyCandidate]) -> Optional[ConflictResolutionReport]:
        """
        Resolve conflicts among a list of policy candidates.
        Returns None if there are no candidates.
        """
        if not candidates:
            return None

        if len(candidates) == 1:
            c = candidates[0]
            return ConflictResolutionReport(
                winning_policy_id=c.policy_id,
                winning_outcome=c.outcome,
                justification="Single applicable policy — no conflict to resolve.",
                precedence_rule_applied="SINGLE_POLICY",
                losing_policies=[],
                conflict_count=0,
            )

        # Check for actual conflict (mixed outcomes)
        outcomes = {c.outcome for c in candidates}
        if len(outcomes) == 1:
            # All agree — no conflict, pick highest-priority
            winner = self._pick_by_scope_then_specificity(candidates)
            return ConflictResolutionReport(
                winning_policy_id=winner.policy_id,
                winning_outcome=winner.outcome,
                justification="All policies agree on outcome; selected by scope/specificity.",
                precedence_rule_applied="UNANIMOUS",
                losing_policies=[],
                conflict_count=0,
            )

        # Apply precedence rules in order
        winner, rule = self._apply_precedence(candidates)
        losers = [
            {"policy_id": c.policy_id, "outcome": c.outcome.value, "reason_lost": rule}
            for c in candidates
            if c.policy_id != winner.policy_id
        ]
        return ConflictResolutionReport(
            winning_policy_id=winner.policy_id,
            winning_outcome=winner.outcome,
            justification=self._build_justification(winner, rule, losers),
            precedence_rule_applied=rule,
            losing_policies=losers,
            conflict_count=len(candidates) - 1,
        )

    def _apply_precedence(
        self, candidates: List[PolicyCandidate]
    ) -> Tuple[PolicyCandidate, str]:
        """Apply precedence rules in order. Returns (winner, rule_name)."""

        # Rule 1: Explicit deny always wins
        explicit_denies = [c for c in candidates if c.is_explicit_deny]
        if explicit_denies:
            winner = self._pick_by_scope_then_specificity(explicit_denies)
            return winner, "EXPLICIT_DENY"

        # Rule 2: Implicit deny wins over allow (deny-by-default safety)
        denies = [c for c in candidates if c.outcome == ConflictOutcome.DENY]
        allows = [c for c in candidates if c.outcome == ConflictOutcome.ALLOW]

        if denies and allows:
            # Rule 3: Scope priority (tenant > org > platform)
            deny_scopes  = min(_SCOPE_PRIORITY[c.scope] for c in denies)
            allow_scopes = min(_SCOPE_PRIORITY[c.scope] for c in allows)

            if deny_scopes < allow_scopes:
                winner = self._pick_by_scope_then_specificity(denies)
                return winner, "SCOPE_PRIORITY_DENY"
            elif allow_scopes < deny_scopes:
                winner = self._pick_by_scope_then_specificity(allows)
                return winner, "SCOPE_PRIORITY_ALLOW"

            # Rule 4: Specificity (more conditions = more specific = wins)
            top_deny  = max(denies, key=lambda c: (c.specificity, c.version))
            top_allow = max(allows, key=lambda c: (c.specificity, c.version))

            if top_deny.specificity > top_allow.specificity:
                return top_deny, "SPECIFICITY_DENY"
            elif top_allow.specificity > top_deny.specificity:
                return top_allow, "SPECIFICITY_ALLOW"

            # Rule 5: Temporal (higher version = newer = wins)
            if top_deny.version >= top_allow.version:
                return top_deny, "TEMPORAL_DENY"
            else:
                return top_allow, "TEMPORAL_ALLOW"

        # Only denies or only allows — pick best
        pool = denies or allows
        winner = self._pick_by_scope_then_specificity(pool)
        outcome_label = "DENY" if denies else "ALLOW"
        return winner, f"UNANIMOUS_{outcome_label}"

    @staticmethod
    def _pick_by_scope_then_specificity(
        candidates: List[PolicyCandidate],
    ) -> PolicyCandidate:
        """Pick the best candidate: narrowest scope → most specific → newest."""
        return max(
            candidates,
            key=lambda c: (
                -_SCOPE_PRIORITY[c.scope],   # Lower priority number = higher precedence
                c.specificity,
                c.version,
            ),
        )

    @staticmethod
    def _build_justification(
        winner: PolicyCandidate,
        rule: str,
        losers: List[Dict[str, Any]],
    ) -> str:
        loser_ids = ", ".join(d["policy_id"] for d in losers[:3])
        return (
            f"Policy '{winner.policy_id}' selected via rule '{rule}' "
            f"(scope={winner.scope}, specificity={winner.specificity}, version={winner.version}). "
            f"Overrode: [{loser_ids}]."
        )
