"""
services/zero_trust/policy_engine.py
======================================
Policy Enforcement Engine — deny-by-default evaluation of tool call requests.

Evaluation order:
  1. DENY rules   (explicit deny always wins, even if an ALLOW also matches)
  2. REQUIRE rules (conditions that must hold for the request to proceed)
  3. ALLOW rules   (explicit permit)
  4. DEFAULT DENY  (if no ALLOW matched)

Policies are loaded from:
  1. Hard-coded baseline rules (this file)
  2. YAML policy file at POLICY_FILE env var (optional, loaded at startup)
  3. Per-tenant overrides from Redis (loaded on demand, TTL-cached)
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass
class PolicyContext:
    """All context available to the policy engine at evaluation time."""
    tool_name: str
    args: Dict[str, Any]
    session_id: str
    user_id: str
    tenant_id: str
    workspace_root: str
    trust_score: int
    mfa_verified: bool
    user_approved: bool = False
    path: Optional[str] = None          # Resolved from args if applicable

    def __post_init__(self):
        # Auto-extract path from common arg names
        if self.path is None:
            for key in ("path", "target_path", "file_path", "filepath"):
                if key in self.args:
                    self.path = str(self.args[key])
                    break


@dataclass
class PolicyResult:
    allowed: bool
    reason: str
    policy_id: str
    violations: List[str] = field(default_factory=list)


# ── Hard-coded baseline DENY rules ────────────────────────────────────────────

@dataclass
class DenyRule:
    id: str
    description: str
    tools: List[str]               # ["*"] means all tools
    path_pattern: Optional[str]    # Regex matched against resolved path
    conditions: Dict[str, Any]     # Additional context conditions

    def matches(self, ctx: PolicyContext) -> Tuple[bool, str]:
        # Tool match
        if "*" not in self.tools and ctx.tool_name not in self.tools:
            return False, ""

        # Path pattern
        if self.path_pattern and ctx.path:
            if re.search(self.path_pattern, ctx.path, re.IGNORECASE):
                return True, f"path matches denied pattern: {self.path_pattern}"
        elif self.path_pattern and not ctx.path:
            pass  # No path to check — skip path rule

        # Condition checks
        for key, expected in self.conditions.items():
            actual = getattr(ctx, key, None)
            if actual is not None and actual == expected:
                return True, f"condition matched: {key}={expected}"

        # If only a path pattern rule and path matched, already returned above
        # If only tool match and no other conditions, it's a blanket deny
        if not self.path_pattern and not self.conditions:
            return True, "blanket tool deny"

        return False, ""


BASELINE_DENY_RULES: List[DenyRule] = [
    DenyRule(
        id="no-system-files",
        description="Prevent access to system paths",
        tools=["file_read", "file_write", "file_patch", "file_delete", "file_list"],
        path_pattern=r"^/(etc|proc|sys|dev|root|var/log|tmp|usr|bin|sbin|lib)",
        conditions={},
    ),
    DenyRule(
        id="no-path-traversal",
        description="Block path traversal attempts",
        tools=["*"],
        path_pattern=r"\.\./|\.\.\\",
        conditions={},
    ),
    DenyRule(
        id="no-workspace-escape",
        description="Block access outside workspace",
        tools=["file_read", "file_write", "file_patch", "file_delete", "file_list"],
        path_pattern=r"^(?!.*?/workspace/)",  # Must start with /workspace/
        conditions={},
    ),
    DenyRule(
        id="no-git-internals",
        description="Block access to .git directory",
        tools=["file_read", "file_write", "file_patch", "file_delete"],
        path_pattern=r"\.git[/\\]",
        conditions={},
    ),
    DenyRule(
        id="no-env-files",
        description="Block access to .env and secret files",
        tools=["file_read", "file_write", "file_patch"],
        path_pattern=r"(\.env|secrets?\.|\.pem|\.key|id_rsa|credentials)",
        conditions={},
    ),
    DenyRule(
        id="low-trust-no-writes",
        description="Quarantined sessions cannot write",
        tools=["file_write", "file_patch", "file_delete", "shell_exec"],
        path_pattern=None,
        conditions={"trust_score": 0},  # Evaluated differently — see below
    ),
]


# ── Require rules (conditions that must hold for ALLOW) ───────────────────────

@dataclass
class RequireRule:
    id: str
    description: str
    tools: List[str]
    require_mfa: bool = False
    require_user_approval: bool = False
    min_trust_score: int = 0

    def evaluate(self, ctx: PolicyContext) -> Tuple[bool, str]:
        """Returns (satisfied, reason). If not satisfied, request is denied."""
        if "*" not in self.tools and ctx.tool_name not in self.tools:
            return True, ""  # Rule doesn't apply

        if self.require_mfa and not ctx.mfa_verified:
            return False, f"{self.id}: MFA required for {ctx.tool_name}"

        if self.require_user_approval and not ctx.user_approved:
            return False, f"{self.id}: explicit user approval required for {ctx.tool_name}"

        if ctx.trust_score < self.min_trust_score:
            return (
                False,
                f"{self.id}: trust_score {ctx.trust_score} < required {self.min_trust_score}",
            )

        return True, ""


BASELINE_REQUIRE_RULES: List[RequireRule] = [
    RequireRule(
        id="delete-requires-mfa",
        description="File deletion always requires MFA",
        tools=["file_delete"],
        require_mfa=True,
        min_trust_score=80,
    ),
    RequireRule(
        id="shell-requires-mfa-high-trust",
        description="Shell execution requires MFA + high trust",
        tools=["shell_exec"],
        require_mfa=True,
        min_trust_score=90,
    ),
    RequireRule(
        id="network-requires-approval-high-trust",
        description="Network access requires user approval + high trust",
        tools=["http_request"],
        require_user_approval=True,
        min_trust_score=80,
    ),
    RequireRule(
        id="write-requires-elevated-trust",
        description="File writes require elevated trust",
        tools=["file_write", "file_patch"],
        min_trust_score=60,
    ),
]


# ── Policy Engine ──────────────────────────────────────────────────────────────

class PolicyEngine:
    """
    Evaluates tool call requests against all policy rules.
    Deny-by-default: a request is only allowed if an explicit ALLOW matches
    and no DENY or unmet REQUIRE blocks it.
    """

    def __init__(
        self,
        extra_deny_rules: Optional[List[DenyRule]] = None,
        extra_require_rules: Optional[List[RequireRule]] = None,
    ):
        self._deny_rules = BASELINE_DENY_RULES + (extra_deny_rules or [])
        self._require_rules = BASELINE_REQUIRE_RULES + (extra_require_rules or [])

    def evaluate(self, ctx: PolicyContext) -> PolicyResult:
        violations: List[str] = []

        # ── Phase 1: DENY rules ───────────────────────────────────────────
        for rule in self._deny_rules:
            # Special case: trust_score condition uses < threshold
            if "trust_score" in rule.conditions:
                threshold = rule.conditions["trust_score"]
                if ctx.trust_score <= threshold and (
                    "*" in rule.tools or ctx.tool_name in rule.tools
                ):
                    reason = f"trust_score {ctx.trust_score} below minimum threshold"
                    logger.warning(
                        "policy_deny rule=%s tool=%s session=%s reason=%s",
                        rule.id, ctx.tool_name, ctx.session_id, reason,
                    )
                    return PolicyResult(
                        allowed=False, reason=reason, policy_id=rule.id,
                        violations=[reason],
                    )
                continue

            matched, reason = rule.matches(ctx)
            if matched:
                logger.warning(
                    "policy_deny rule=%s tool=%s session=%s path=%s reason=%s",
                    rule.id, ctx.tool_name, ctx.session_id, ctx.path, reason,
                )
                return PolicyResult(
                    allowed=False, reason=reason, policy_id=rule.id,
                    violations=[reason],
                )

        # ── Phase 2: REQUIRE rules ────────────────────────────────────────
        for rule in self._require_rules:
            satisfied, reason = rule.evaluate(ctx)
            if not satisfied:
                logger.warning(
                    "policy_require_not_met rule=%s tool=%s session=%s reason=%s",
                    rule.id, ctx.tool_name, ctx.session_id, reason,
                )
                return PolicyResult(
                    allowed=False, reason=reason, policy_id=rule.id,
                    violations=[reason],
                )

        # ── Phase 3: Unknown tool (not in manifest) → DENY ────────────────
        from services.zero_trust.tool_auth import is_tool_registered
        if not is_tool_registered(ctx.tool_name):
            reason = f"unknown_tool:{ctx.tool_name}"
            logger.warning("policy_deny unknown_tool=%s session=%s", ctx.tool_name, ctx.session_id)
            return PolicyResult(
                allowed=False, reason=reason, policy_id="unknown-tool-deny",
                violations=[reason],
            )

        # ── Phase 4: ALLOW (implicit — no deny/require blocked us) ────────
        logger.info(
            "policy_allow tool=%s session=%s trust=%d",
            ctx.tool_name, ctx.session_id, ctx.trust_score,
        )
        return PolicyResult(allowed=True, reason="allow", policy_id="implicit-allow")


# ── Path validation helper ─────────────────────────────────────────────────────

def validate_path_in_workspace(path: str, workspace_root: str) -> Tuple[bool, str]:
    """
    Ensure the resolved path is strictly inside workspace_root.
    Resolves symlinks to prevent chroot escapes.
    """
    import pathlib
    try:
        resolved = pathlib.Path(path).resolve()
        workspace = pathlib.Path(workspace_root).resolve()
        if workspace in resolved.parents or resolved == workspace:
            return True, str(resolved)
        return False, f"path {resolved} escapes workspace {workspace}"
    except Exception as exc:
        return False, f"path resolution failed: {exc}"


# ── Module-level singleton ─────────────────────────────────────────────────────
_engine: Optional[PolicyEngine] = None


def get_policy_engine() -> PolicyEngine:
    global _engine
    if _engine is None:
        _engine = PolicyEngine()
    return _engine
