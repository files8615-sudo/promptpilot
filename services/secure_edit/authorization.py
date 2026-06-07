"""
RBAC Authorization Service — scope token enforcement for edit proposals.

Enforces the least-privilege permission model defined in the blueprint:
  - Role-based scope grants
  - Per-tool minimum scope requirements
  - Server-side re-validation at execution time (not just proposal time)
"""
from __future__ import annotations

import logging
from fnmatch import fnmatch
from pathlib import Path
from typing import Optional

from .models import EditProposal, RISK_NONE, RISK_LOW, RISK_MEDIUM, RISK_HIGH, RISK_CRITICAL, risk_gte
from .path_jail import SecurityError

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Role definitions — maps role name to granted scope tokens
# ---------------------------------------------------------------------------
ROLE_SCOPES: dict[str, list[str]] = {
    "viewer": [
        "read:*",
    ],
    "developer": [
        "read:*",
        "edit:src/**",
        "create:src/**",
    ],
    "senior_developer": [
        "read:*",
        "edit:**",
        "create:**",
        "delete:src/**",
    ],
    "admin": [
        "*",
    ],
}

# Max risk level that each role can have auto-approved (no manual approval gate).
# NONE means every write requires approval — this is the default for all roles.
ROLE_MAX_AUTO_APPROVE: dict[str, str] = {
    "viewer": RISK_NONE,
    "developer": RISK_LOW,
    "senior_developer": RISK_MEDIUM,
    "admin": RISK_HIGH,
}

# Roles that require MFA for CRITICAL operations
ROLE_MFA_REQUIRED_FOR: dict[str, list[str]] = {
    "admin": [RISK_CRITICAL],
}

# ---------------------------------------------------------------------------
# Tool → minimum required scope mapping
# ---------------------------------------------------------------------------
TOOL_REQUIRED_SCOPE: dict[str, str] = {
    "file_read":   "read",
    "file_patch":  "edit",
    "file_write":  "edit",      # overwrite; "create" for new files handled separately
    "file_create": "create",
    "file_delete": "delete",
    "shell_exec":  "exec",
    "db_write":    "db:write",
    "env_read":    "env:read",
    "env_write":   "env:write",
}

# Tool risk levels (default; PathJail may elevate these)
TOOL_DEFAULT_RISK: dict[str, str] = {
    "file_read":   RISK_NONE,
    "file_patch":  RISK_MEDIUM,
    "file_write":  RISK_HIGH,
    "file_create": RISK_MEDIUM,
    "file_delete": RISK_CRITICAL,
    "shell_exec":  RISK_CRITICAL,
    "db_write":    RISK_HIGH,
    "env_read":    RISK_MEDIUM,
    "env_write":   RISK_CRITICAL,
}


class AuthorizationError(PermissionError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"[{code}] {message}")


class AuthorizationService:
    """
    Validates that an EditProposal is permitted under the requesting user's RBAC role.

    This check runs TWICE:
      1. At proposal creation time (fast path — give early error to agent).
      2. At execution time (hard gate — prevents TOCTOU attacks).
    """

    def get_role_scopes(self, role: str) -> list[str]:
        return ROLE_SCOPES.get(role, [])

    def classify_risk(self, tool_name: str, target_path: str) -> str:
        """Determine risk level for a tool + path combination."""
        base_risk = TOOL_DEFAULT_RISK.get(tool_name, RISK_HIGH)
        # Elevate risk if path is sensitive (even if not banned)
        sensitive_patterns = ["config*", "settings*", "*.yaml", "*.yml", "*.toml", "*.ini", "Dockerfile*", "*.sql"]
        name = Path(target_path).name
        for p in sensitive_patterns:
            if fnmatch(name, p):
                if not risk_gte(base_risk, RISK_HIGH):
                    return RISK_HIGH
        return base_risk

    def _scope_matches(self, scope_token: str, action: str, path: str) -> bool:
        """Check if a single scope token grants the action on the path."""
        if scope_token == "*":
            return True
        parts = scope_token.split(":", 2)
        if len(parts) < 2:
            return False
        token_action, token_glob = parts[0], parts[1]
        # Negative scopes (no-delete:*, no-touch:**) never grant permission
        if token_action.startswith("no-"):
            return False
        if token_action != action and token_action != "*":
            return False
        # Some callers provide absolute workspace-scoped paths like '/workspace/src/...'
        # Normalize by stripping a leading '/workspace/' prefix if present so that
        # scope globs like 'src/**' match as intended in tests.
        rel_path = path
        if isinstance(path, str) and path.startswith("/workspace/"):
            rel_path = path[len("/workspace/"):]
        # Also strip a leading './' or leading '/' for robustness
        if isinstance(rel_path, str) and rel_path.startswith("./"):
            rel_path = rel_path[2:]
        if isinstance(rel_path, str) and rel_path.startswith("/"):
            rel_path = rel_path[1:]

        return fnmatch(rel_path, token_glob) or fnmatch(Path(rel_path).name, token_glob)

    def _is_denied_by_negative(self, scopes: list[str], action: str, path: str) -> bool:
        """Return True if any negative scope explicitly denies the action."""
        for scope in scopes:
            parts = scope.split(":", 2)
            if len(parts) < 2:
                continue
            token_action = parts[0]
            if not token_action.startswith("no-"):
                continue
            denied_action = token_action[3:]  # strip "no-"
            token_glob = parts[1]
            if denied_action == action and fnmatch(path, token_glob):
                return True
        return False

    def has_scope(self, scopes: list[str], action: str, path: str) -> bool:
        """Return True if the scope list grants `action` on `path`."""
        if self._is_denied_by_negative(scopes, action, path):
            return False
        return any(self._scope_matches(s, action, path) for s in scopes)

    async def check(
        self,
        proposal: EditProposal,
        *,
        user_role: str,
        mfa_verified: bool = False,
    ) -> None:
        """
        Validate an EditProposal against RBAC rules.

        Raises AuthorizationError on any policy violation.
        """
        role_scopes = self.get_role_scopes(user_role)
        combined_scopes = list(set(list(proposal.scope_tokens) + role_scopes))

        # 1. Determine required action from tool name
        action = TOOL_REQUIRED_SCOPE.get(proposal.tool_name)
        if action is None:
            raise AuthorizationError(
                "UNKNOWN_TOOL",
                f"Tool '{proposal.tool_name}' is not in the allowed tool registry",
            )

        # 2. Check scope grants the action on the target path
        if not self.has_scope(combined_scopes, action, proposal.target_path):
            raise AuthorizationError(
                "SCOPE_DENIED",
                f"Role '{user_role}' with scopes {combined_scopes!r} does not grant "
                f"'{action}' on '{proposal.target_path}'",
            )

        # 3. MFA gate for roles that require it on CRITICAL
        mfa_required_for = ROLE_MFA_REQUIRED_FOR.get(user_role, [])
        if proposal.risk_level in mfa_required_for and not mfa_verified:
            raise AuthorizationError(
                "MFA_REQUIRED",
                f"Operation risk={proposal.risk_level} requires MFA for role '{user_role}'",
            )

        logger.info(
            "AuthorizationService.check PASSED | proposal=%s user=%s role=%s risk=%s",
            proposal.proposal_id, proposal.user_id, user_role, proposal.risk_level,
        )
