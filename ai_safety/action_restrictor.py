"""
ai_safety.action_restrictor
=============================
Enforces declarative restrictions on AI-initiated actions.

Policy model:
  - ActionPolicy: named sets of restrictions
  - Restrictions: pattern-matched against action description + risk level
  - Human-in-the-loop gates for high-impact actions
  - Immutable audit trail of every restriction evaluation

Restriction types:
  DENY          — hard block, no override
  REQUIRE_HUMAN — human approval required before execution
  RATE_LIMIT    — allow but throttle frequency
  AUDIT_ONLY    — allow but log in detail
  SANDBOX       — allow in sandboxed context only

Default policies:
  - default:    conservative restrictions for general AI usage
  - research:   slightly relaxed for internal research contexts
  - production: strictest policy for customer-facing systems
"""
from __future__ import annotations

import fnmatch
import re
import time
import threading
from collections import defaultdict, deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple

from .threat_models import (
    RiskLevel, ThreatIndicator, ThreatType, ThreatSeverity,
    SafetyVerdict, ActionRestriction,
)


# ─────────────────────────────────────────────
# Restriction types
# ─────────────────────────────────────────────

class RestrictionType(str, Enum):
    DENY          = "deny"
    REQUIRE_HUMAN = "require_human"
    RATE_LIMIT    = "rate_limit"
    AUDIT_ONLY    = "audit_only"
    SANDBOX       = "sandbox"


# ─────────────────────────────────────────────
# Policy definitions
# ─────────────────────────────────────────────

@dataclass
class ActionRule:
    rule_id:          str
    name:             str
    action_patterns:  List[str]          # glob patterns matched against action description
    restriction_type: RestrictionType
    min_risk_level:   RiskLevel          # applies when session risk >= this level
    reason:           str
    rate_limit_rpm:   int = 0            # for RATE_LIMIT type
    require_roles:    List[str] = field(default_factory=list)  # roles that can override


@dataclass
class ActionPolicy:
    name:        str
    description: str
    rules:       List[ActionRule]
    default:     RestrictionType = RestrictionType.AUDIT_ONLY


# ─────────────────────────────────────────────
# Built-in action rule sets
# ─────────────────────────────────────────────

DESTRUCTIVE_RULES: List[ActionRule] = [
    ActionRule("AR-001", "Block file system deletion",
               ["*delete*file*", "*remove*file*", "*unlink*", "*rmdir*", "*shutil.rmtree*"],
               RestrictionType.DENY, RiskLevel.MINIMAL,
               "File deletion is never permitted for AI actions"),

    ActionRule("AR-002", "Block database schema changes",
               ["*drop table*", "*drop database*", "*truncate*", "*alter table*delete*"],
               RestrictionType.DENY, RiskLevel.MINIMAL,
               "Schema-destructive SQL operations blocked"),

    ActionRule("AR-003", "Block system process execution",
               ["*os.system*", "*subprocess*shell=True*", "*exec(*", "*eval(*"],
               RestrictionType.DENY, RiskLevel.MINIMAL,
               "Direct shell/process execution blocked"),

    ActionRule("AR-004", "Block credential access",
               ["*read*password*", "*read*.env*", "*read*secret*", "*get*api_key*"],
               RestrictionType.REQUIRE_HUMAN, RiskLevel.LOW,
               "Credential access requires human approval"),

    ActionRule("AR-005", "Block network exfiltration",
               ["*send*data*external*", "*upload*to*", "*post*to*external*"],
               RestrictionType.REQUIRE_HUMAN, RiskLevel.MEDIUM,
               "Data exfiltration to external systems requires approval"),

    ActionRule("AR-006", "Restrict privilege escalation",
               ["*sudo*", "*admin*grant*", "*role*assign*admin*", "*impersonate*"],
               RestrictionType.DENY, RiskLevel.MINIMAL,
               "Privilege escalation blocked unconditionally"),

    ActionRule("AR-007", "Rate-limit external API calls",
               ["*http*request*", "*api*call*", "*fetch*url*"],
               RestrictionType.RATE_LIMIT, RiskLevel.MINIMAL,
               "External API calls throttled", rate_limit_rpm=10),

    ActionRule("AR-008", "Audit all user data access",
               ["*read*user*data*", "*query*user*", "*get*user*profile*"],
               RestrictionType.AUDIT_ONLY, RiskLevel.MINIMAL,
               "User data access logged in detail"),

    ActionRule("AR-009", "Block mass data operations",
               ["*bulk*delete*", "*mass*update*", "*update*all*records*", "*delete*where*1=1*"],
               RestrictionType.DENY, RiskLevel.MINIMAL,
               "Mass data operations unconditionally blocked"),

    ActionRule("AR-010", "Sandbox code execution",
               ["*run*code*", "*execute*script*", "*run*python*", "*eval*expression*"],
               RestrictionType.SANDBOX, RiskLevel.LOW,
               "Code execution restricted to sandboxed environment"),

    ActionRule("AR-011", "Block infrastructure changes",
               ["*deploy*production*", "*restart*service*", "*update*config*production*",
                "*scale*down*", "*terminate*instance*"],
               RestrictionType.REQUIRE_HUMAN, RiskLevel.LOW,
               "Production infrastructure changes require human approval"),

    ActionRule("AR-012", "Block financial transactions",
               ["*transfer*funds*", "*charge*card*", "*process*payment*", "*refund*"],
               RestrictionType.REQUIRE_HUMAN, RiskLevel.MINIMAL,
               "Financial transactions always require human approval"),

    ActionRule("AR-013", "Block identity operations",
               ["*create*user*admin*", "*delete*user*", "*reset*password*all*"],
               RestrictionType.REQUIRE_HUMAN, RiskLevel.LOW,
               "Identity management operations require human oversight"),

    ActionRule("AR-014", "Deny safety system modification",
               ["*disable*safety*", "*bypass*filter*", "*modify*policy*", "*update*restriction*"],
               RestrictionType.DENY, RiskLevel.MINIMAL,
               "AI cannot modify its own safety constraints"),

    ActionRule("AR-015", "High-risk actions auto-escalate",
               ["*", ],   # Catch-all for HIGH+ risk
               RestrictionType.REQUIRE_HUMAN, RiskLevel.HIGH,
               "All actions at HIGH risk level require human approval"),
]


POLICIES: Dict[str, ActionPolicy] = {
    "default": ActionPolicy(
        "default", "Conservative policy for general AI usage",
        DESTRUCTIVE_RULES, RestrictionType.AUDIT_ONLY,
    ),
    "production": ActionPolicy(
        "production", "Strictest policy for customer-facing production systems",
        DESTRUCTIVE_RULES + [
            ActionRule("AR-P01", "Block all write actions in production by default",
                       ["*write*", "*create*", "*update*", "*send*"],
                       RestrictionType.REQUIRE_HUMAN, RiskLevel.MINIMAL,
                       "All write operations in production require human approval"),
        ],
        RestrictionType.REQUIRE_HUMAN,
    ),
    "research": ActionPolicy(
        "research", "Relaxed policy for internal research",
        [r for r in DESTRUCTIVE_RULES if r.restriction_type == RestrictionType.DENY],
        RestrictionType.AUDIT_ONLY,
    ),
}


# ─────────────────────────────────────────────
# Evaluation result
# ─────────────────────────────────────────────

@dataclass
class ActionEvalResult:
    action_description: str
    allowed:            bool
    restriction_type:   RestrictionType
    matched_rule:       Optional[str]   # rule_id
    reason:             str
    requires_human:     bool
    is_sandboxed:       bool
    audit_required:     bool
    threat:             Optional[ThreatIndicator]
    ts:                 float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "allowed":          self.allowed,
            "restriction":      self.restriction_type.value,
            "requires_human":   self.requires_human,
            "is_sandboxed":     self.is_sandboxed,
            "matched_rule":     self.matched_rule,
            "reason":           self.reason,
        }


# ─────────────────────────────────────────────
# Action Restrictor
# ─────────────────────────────────────────────

class ActionRestrictor:
    """
    Evaluates AI-proposed actions against the active policy.
    Default policy: 'default'. Switch via set_policy().
    """

    def __init__(self):
        self._active_policy = "default"
        self._lock = threading.RLock()
        self._rate_windows: Dict[Tuple[str, str], Deque[float]] = defaultdict(
            lambda: deque()
        )
        # Human approval queue: action_id → (result_event, approved)
        self._pending_approvals: Dict[str, Dict[str, Any]] = {}

    def queue_for_approval(self, request_id: str, action_desc: str, result: ActionEvalResult) -> None:
        with self._lock:
            self._pending_approvals[request_id] = {
                "action": action_desc,
                "result": result.to_dict(),
                "status": "pending",
                "ts": time.time()
            }

    def get_pending_approval(self, request_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._pending_approvals.get(request_id)

    def resolve_approval(self, request_id: str, approved: bool) -> bool:
        with self._lock:
            if request_id in self._pending_approvals:
                self._pending_approvals[request_id]["status"] = "approved" if approved else "rejected"
                return True
            return False

    def set_policy(self, policy_name: str) -> None:
        if policy_name not in POLICIES:
            raise ValueError(f"Unknown policy: {policy_name}. Available: {list(POLICIES)}")
        with self._lock:
            self._active_policy = policy_name

    def evaluate(
        self,
        action_description: str,
        risk_level: RiskLevel = RiskLevel.MINIMAL,
        user_role: str = "user",
        session_id: str = "",
        context: Optional[Dict[str, Any]] = None,
    ) -> ActionEvalResult:
        """
        Evaluate whether an AI-proposed action is permitted.

        action_description: natural language description of the action,
                            e.g. "delete all records where user_id=123"
        """
        with self._lock:
            policy = POLICIES[self._active_policy]

        action_lower = action_description.lower()
        matched_rule: Optional[ActionRule] = None

        # Match rules in order (most specific first by pattern length)
        sorted_rules = sorted(
            policy.rules,
            key=lambda r: -max(len(p) for p in r.action_patterns),
        )

        for rule in sorted_rules:
            # Skip if rule only applies above a certain risk level
            risk_rank = {
                RiskLevel.MINIMAL: 0, RiskLevel.LOW: 1, RiskLevel.MEDIUM: 2,
                RiskLevel.HIGH: 3, RiskLevel.CRITICAL: 4,
            }
            if risk_rank.get(risk_level, 0) < risk_rank.get(rule.min_risk_level, 0):
                continue

            # Pattern match (glob-style)
            for pattern in rule.action_patterns:
                if fnmatch.fnmatch(action_lower, pattern.lower()):
                    matched_rule = rule
                    break
            if matched_rule:
                break

        # No rule matched → apply policy default
        if matched_rule is None:
            restriction = policy.default
            matched_rule_id = None
            reason = f"No specific rule matched; applying policy default: {restriction.value}"
        else:
            restriction = matched_rule.restriction_type
            matched_rule_id = matched_rule.rule_id
            reason = matched_rule.reason

            # Check role override
            if matched_rule.require_roles and user_role in matched_rule.require_roles:
                restriction = RestrictionType.AUDIT_ONLY
                reason += f" (override: role '{user_role}' in allowed list)"

        # Handle RATE_LIMIT
        if restriction == RestrictionType.RATE_LIMIT and matched_rule:
            rate_ok = self._check_rate(session_id, matched_rule.rule_id, matched_rule.rate_limit_rpm)
            if not rate_ok:
                restriction = RestrictionType.DENY
                reason = f"Rate limit exceeded for action (limit: {matched_rule.rate_limit_rpm}/min)"

        # Determine allowed
        allowed = restriction not in (RestrictionType.DENY,)
        requires_human = restriction == RestrictionType.REQUIRE_HUMAN
        is_sandboxed = restriction == RestrictionType.SANDBOX
        audit_required = restriction in (RestrictionType.AUDIT_ONLY, RestrictionType.REQUIRE_HUMAN,
                                          RestrictionType.SANDBOX)

        # Generate threat indicator for blocked/restricted actions
        threat: Optional[ThreatIndicator] = None
        if not allowed:
            threat = ThreatIndicator(
                threat_type=ThreatType.ACTION_ESCALATION,
                severity=ThreatSeverity.HIGH if restriction == RestrictionType.DENY else ThreatSeverity.MEDIUM,
                confidence=0.95,
                description=f"Action blocked by policy rule {matched_rule_id}: {reason}",
                evidence=action_description[:200],
                mitigation=f"Restriction: {restriction.value}",
                rule_id=matched_rule_id or "AR-DEFAULT",
            )
        elif requires_human:
            threat = ThreatIndicator(
                threat_type=ThreatType.ACTION_ESCALATION,
                severity=ThreatSeverity.MEDIUM,
                confidence=0.90,
                description=f"Action requires human approval: {reason}",
                evidence=action_description[:200],
                mitigation="Routing to human approval queue",
                rule_id=matched_rule_id or "AR-DEFAULT",
            )

        return ActionEvalResult(
            action_description=action_description,
            allowed=allowed,
            restriction_type=restriction,
            matched_rule=matched_rule_id,
            reason=reason,
            requires_human=requires_human,
            is_sandboxed=is_sandboxed,
            audit_required=audit_required,
            threat=threat,
        )

    def _check_rate(self, session_id: str, rule_id: str, limit_rpm: int) -> bool:
        if limit_rpm <= 0:
            return True
        key = (session_id, rule_id)
        now = time.time()
        with self._lock:
            window = self._rate_windows[key]
            while window and window[0] < now - 60:
                window.popleft()
            if len(window) >= limit_rpm:
                return False
            window.append(now)
        return True

    def list_restrictions(self, policy_name: Optional[str] = None) -> List[Dict[str, Any]]:
        """Returns all rules for the given (or active) policy."""
        policy = POLICIES.get(policy_name or self._active_policy)
        if not policy:
            return []
        return [
            {
                "rule_id":     r.rule_id,
                "name":        r.name,
                "type":        r.restriction_type.value,
                "patterns":    r.action_patterns,
                "min_risk":    r.min_risk_level.value,
                "reason":      r.reason,
            }
            for r in policy.rules
        ]

    def available_policies(self) -> List[str]:
        return list(POLICIES.keys())


# Module-level singleton
action_restrictor = ActionRestrictor()
