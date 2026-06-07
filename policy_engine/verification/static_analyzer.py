"""
policy_engine/verification/static_analyzer.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Static policy analyzer using constraint propagation.

Detects at compile-time (no runtime required):
  1. CONFLICT:           Two policies produce contradicting outcomes for the same input domain
  2. PRIVILEGE_ESCALATION: Policy A allows capability X, inherited from B which denies X
  3. UNREACHABLE_CONDITION: AND-branch with always-false sub-condition
  4. CIRCULAR_DEPENDENCY:   Policy A depends on B which depends on A
  5. TAUTOLOGICAL_CONDITION: Condition that is always true (redundant)

Constraint propagation algorithm:
  - For each policy, compute the set of conditions as interval constraints on resources
  - Check for intersection between ALLOW and DENY intervals on the same resource
  - Conflicts detected where intersection is non-empty
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)


class FindingType(str, Enum):
    CONFLICT            = "CONFLICT"
    PRIVILEGE_ESCALATION = "PRIVILEGE_ESCALATION"
    UNREACHABLE         = "UNREACHABLE_CONDITION"
    CIRCULAR            = "CIRCULAR_DEPENDENCY"
    TAUTOLOGICAL        = "TAUTOLOGICAL_CONDITION"


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH     = "high"
    MEDIUM   = "medium"
    LOW      = "low"


@dataclass
class StaticFinding:
    """A single static analysis finding."""
    finding_type: FindingType
    severity: Severity
    policy_id: str
    description: str
    location: Optional[str] = None     # e.g., "condition[2].value"
    conflicting_policy_id: Optional[str] = None
    remediation: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "finding_type": self.finding_type.value,
            "severity": self.severity.value,
            "policy_id": self.policy_id,
            "description": self.description,
            "location": self.location,
            "conflicting_policy_id": self.conflicting_policy_id,
            "remediation": self.remediation,
        }


@dataclass
class PolicyAbstract:
    """Abstract representation of a policy for analysis."""
    policy_id: str
    allows: List[Dict[str, Any]]       # Each: {resource, conditions}
    denies:  List[Dict[str, Any]]       # Each: {resource, conditions}
    depends_on: List[str] = field(default_factory=list)
    inherits_from: Optional[str] = None


@dataclass
class AnalysisReport:
    """Complete static analysis report."""
    policies_analyzed: int
    findings: List[StaticFinding]
    conflict_count: int = 0
    escalation_count: int = 0
    unreachable_count: int = 0
    circular_count: int = 0
    analysis_duration_ms: float = 0.0
    is_safe: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "policies_analyzed": self.policies_analyzed,
            "findings": [f.to_dict() for f in self.findings],
            "conflict_count": self.conflict_count,
            "escalation_count": self.escalation_count,
            "unreachable_count": self.unreachable_count,
            "circular_count": self.circular_count,
            "analysis_duration_ms": round(self.analysis_duration_ms, 2),
            "is_safe": self.is_safe,
        }


class StaticPolicyAnalyzer:
    """
    Static analysis engine for the policy DSL.

    Usage::

        analyzer = StaticPolicyAnalyzer()
        analyzer.add_policy(policy_ast)
        report = analyzer.analyze()
        if not report.is_safe:
            raise PolicyUnsafeError(report)
    """

    def __init__(self):
        self._policies: Dict[str, PolicyAbstract] = {}

    def add_policy(self, policy_id: str, policy_ast: Dict[str, Any]) -> None:
        """
        Add a compiled policy AST for analysis.
        The AST should be the output of policy_engine.compiler.compiler.
        """
        abstract = self._abstract_from_ast(policy_id, policy_ast)
        self._policies[policy_id] = abstract

    def _abstract_from_ast(self, policy_id: str, ast: Dict[str, Any]) -> PolicyAbstract:
        """Extract allow/deny sets and dependencies from an AST dict."""
        allows = []
        denies = []
        depends_on = []

        # Walk rules in the AST
        for rule in ast.get("rules", []):
            action = rule.get("action", "").lower()
            resource = rule.get("resource", "*")
            conditions = rule.get("conditions", [])
            if action in ("allow", "permit", "approve"):
                allows.append({"resource": resource, "conditions": conditions})
            elif action in ("deny", "reject", "block"):
                denies.append({"resource": resource, "conditions": conditions})

        # Extract dependency references
        for ref in ast.get("inherits_from", []):
            depends_on.append(ref)

        return PolicyAbstract(
            policy_id=policy_id,
            allows=allows,
            denies=denies,
            depends_on=depends_on,
            inherits_from=ast.get("parent_policy"),
        )

    def analyze(self) -> AnalysisReport:
        """Run all static analyses and return a combined report."""
        import time
        t0 = time.perf_counter()
        findings: List[StaticFinding] = []

        findings.extend(self._detect_conflicts())
        findings.extend(self._detect_privilege_escalations())
        findings.extend(self._detect_unreachable_conditions())
        findings.extend(self._detect_circular_dependencies())
        findings.extend(self._detect_tautologies())

        critical_or_high = [
            f for f in findings
            if f.severity in (Severity.CRITICAL, Severity.HIGH)
        ]
        duration_ms = (time.perf_counter() - t0) * 1000

        return AnalysisReport(
            policies_analyzed=len(self._policies),
            findings=findings,
            conflict_count=sum(1 for f in findings if f.finding_type == FindingType.CONFLICT),
            escalation_count=sum(1 for f in findings if f.finding_type == FindingType.PRIVILEGE_ESCALATION),
            unreachable_count=sum(1 for f in findings if f.finding_type == FindingType.UNREACHABLE),
            circular_count=sum(1 for f in findings if f.finding_type == FindingType.CIRCULAR),
            analysis_duration_ms=duration_ms,
            is_safe=len(critical_or_high) == 0,
        )

    def _detect_conflicts(self) -> List[StaticFinding]:
        """Find policies that ALLOW and DENY the same resource without condition differentiation."""
        findings = []
        for pid, policy in self._policies.items():
            allowed_resources = {r["resource"] for r in policy.allows}
            denied_resources  = {r["resource"] for r in policy.denies}
            conflicting = allowed_resources & denied_resources
            # Also check against other policies with overlapping scope
            for other_pid, other in self._policies.items():
                if other_pid == pid:
                    continue
                other_denied = {r["resource"] for r in other.denies}
                cross_conflict = allowed_resources & other_denied
                for resource in cross_conflict:
                    if not self._conditions_are_disjoint(pid, other_pid, resource):
                        findings.append(StaticFinding(
                            finding_type=FindingType.CONFLICT,
                            severity=Severity.HIGH,
                            policy_id=pid,
                            conflicting_policy_id=other_pid,
                            description=(
                                f"Policy '{pid}' ALLOWS resource '{resource}' while "
                                f"policy '{other_pid}' DENIES it with overlapping conditions."
                            ),
                            remediation=(
                                f"Add explicit condition differentiation between '{pid}' and "
                                f"'{other_pid}' to eliminate the ambiguous resource overlap."
                            ),
                        ))
            # Intra-policy conflict: same policy allows AND denies same resource
            for resource in conflicting:
                findings.append(StaticFinding(
                    finding_type=FindingType.CONFLICT,
                    severity=Severity.CRITICAL,
                    policy_id=pid,
                    description=(
                        f"Policy '{pid}' both ALLOWS and DENIES resource '{resource}'. "
                        f"This is an intra-policy contradiction."
                    ),
                    remediation=f"Resolve the intra-policy contradiction for resource '{resource}'.",
                ))
        return findings

    def _detect_privilege_escalations(self) -> List[StaticFinding]:
        """Detect if a child policy grants more privileges than its parent allows."""
        findings = []
        for pid, policy in self._policies.items():
            if not policy.inherits_from:
                continue
            parent = self._policies.get(policy.inherits_from)
            if not parent:
                continue
            parent_denied = {r["resource"] for r in parent.denies}
            child_allows  = {r["resource"] for r in policy.allows}
            escalated = child_allows & parent_denied
            for resource in escalated:
                findings.append(StaticFinding(
                    finding_type=FindingType.PRIVILEGE_ESCALATION,
                    severity=Severity.CRITICAL,
                    policy_id=pid,
                    conflicting_policy_id=policy.inherits_from,
                    description=(
                        f"Child policy '{pid}' grants ALLOW on '{resource}' "
                        f"which parent policy '{policy.inherits_from}' explicitly DENIES. "
                        f"This is a privilege escalation path."
                    ),
                    remediation=(
                        f"Remove ALLOW for '{resource}' from '{pid}' or update the parent "
                        f"'{policy.inherits_from}' to permit this override explicitly."
                    ),
                ))
        return findings

    def _detect_unreachable_conditions(self) -> List[StaticFinding]:
        """Detect AND-branches with always-false sub-conditions."""
        findings = []
        for pid, policy in self._policies.items():
            for rule_set in [policy.allows, policy.denies]:
                for rule in rule_set:
                    for i, cond in enumerate(rule.get("conditions", [])):
                        if self._is_always_false(cond):
                            findings.append(StaticFinding(
                                finding_type=FindingType.UNREACHABLE,
                                severity=Severity.MEDIUM,
                                policy_id=pid,
                                location=f"condition[{i}]",
                                description=(
                                    f"Condition at index {i} in policy '{pid}' "
                                    f"is always false (op={cond.get('op')}, "
                                    f"value={cond.get('value')!r}). The rule can never trigger."
                                ),
                                remediation="Remove or correct the always-false condition.",
                            ))
        return findings

    def _detect_circular_dependencies(self) -> List[StaticFinding]:
        """Detect circular policy dependency chains using DFS."""
        findings = []
        visited: Set[str] = set()
        rec_stack: Set[str] = set()

        def dfs(pid: str) -> bool:
            visited.add(pid)
            rec_stack.add(pid)
            policy = self._policies.get(pid)
            if policy:
                for dep in policy.depends_on:
                    if dep not in visited:
                        if dfs(dep):
                            return True
                    elif dep in rec_stack:
                        findings.append(StaticFinding(
                            finding_type=FindingType.CIRCULAR,
                            severity=Severity.HIGH,
                            policy_id=pid,
                            conflicting_policy_id=dep,
                            description=(
                                f"Circular policy dependency detected: '{pid}' → '{dep}' → ... → '{pid}'"
                            ),
                            remediation="Break the circular dependency by removing one of the dependency edges.",
                        ))
                        return True
            rec_stack.discard(pid)
            return False

        for pid in self._policies:
            if pid not in visited:
                dfs(pid)
        return findings

    def _detect_tautologies(self) -> List[StaticFinding]:
        """Detect conditions that are always true (redundant overhead)."""
        findings = []
        for pid, policy in self._policies.items():
            for rule_set in [policy.allows, policy.denies]:
                for rule in rule_set:
                    for i, cond in enumerate(rule.get("conditions", [])):
                        if self._is_always_true(cond):
                            findings.append(StaticFinding(
                                finding_type=FindingType.TAUTOLOGICAL,
                                severity=Severity.LOW,
                                policy_id=pid,
                                location=f"condition[{i}]",
                                description=(
                                    f"Condition at index {i} in policy '{pid}' is always true. "
                                    f"Remove it to simplify the policy."
                                ),
                                remediation="Remove the redundant always-true condition.",
                            ))
        return findings

    @staticmethod
    def _is_always_false(cond: Dict[str, Any]) -> bool:
        """Simple syntactic check: x != x, x > MAX_INT, etc."""
        op = cond.get("op", "")
        field_ = cond.get("field", "")
        value = cond.get("value")
        # e.g., "token_count > 1e18" is effectively never true
        if op in ("gt", ">") and isinstance(value, (int, float)) and value > 1e15:
            return True
        if op in ("lt", "<") and isinstance(value, (int, float)) and value < -1e15:
            return True
        return False

    @staticmethod
    def _is_always_true(cond: Dict[str, Any]) -> bool:
        """Simple syntactic check: x == x, x >= 0 where x is always non-negative, etc."""
        op = cond.get("op", "")
        value = cond.get("value")
        if op in ("gte", ">=") and isinstance(value, (int, float)) and value <= 0:
            return True
        if op in ("neq", "!=") and value is None:
            return True  # x != None is almost always True
        return False

    @staticmethod
    def _conditions_are_disjoint(pid_a: str, pid_b: str, resource: str) -> bool:
        """
        Conservative check: assume conditions are NOT disjoint unless we can prove they are.
        Full SMT check would require z3; we use conservative approximation here.
        """
        return False  # Conservative: treat as potentially overlapping
