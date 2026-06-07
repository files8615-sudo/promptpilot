"""
Canonical data models for the Secure Code-Edit Workflow.

Every file mutation in the system MUST flow through an EditProposal.
No write is ever performed without an approved, non-expired, integrity-
verified proposal bound to the requesting user's active session.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4


# ---------------------------------------------------------------------------
# Risk Level constants
# ---------------------------------------------------------------------------
RISK_NONE     = "NONE"
RISK_LOW      = "LOW"
RISK_MEDIUM   = "MEDIUM"
RISK_HIGH     = "HIGH"
RISK_CRITICAL = "CRITICAL"

_RISK_ORDER = {RISK_NONE: 0, RISK_LOW: 1, RISK_MEDIUM: 2, RISK_HIGH: 3, RISK_CRITICAL: 4}


def risk_gte(a: str, b: str) -> bool:
    """Return True if risk level `a` is >= risk level `b`."""
    return _RISK_ORDER.get(a, 0) >= _RISK_ORDER.get(b, 0)


# ---------------------------------------------------------------------------
# Tool call descriptor
# ---------------------------------------------------------------------------
@dataclass
class ToolCall:
    """Describes a single tool invocation from an agent or extension."""
    tool_name: str           # e.g. "file_patch", "file_write", "file_delete"
    target_path: str         # Raw path as provided by the agent (not yet validated)
    content: str = ""        # New file content (for file_write)
    patch: str = ""          # Unified diff text (for file_patch)
    metadata: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Request context — injected from middleware
# ---------------------------------------------------------------------------
@dataclass
class RequestContext:
    user_id: str
    session_id: str
    workspace_root: str
    user_scopes: list[str]   # RBAC scope tokens
    user_role: str           # viewer | developer | senior_developer | admin
    trace_id: str
    ip_address: str = ""
    user_agent: str = ""
    mfa_verified: bool = False


# ---------------------------------------------------------------------------
# Edit Proposal — immutable canonical contract
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class EditProposal:
    """
    Immutable, signed, time-bounded contract for a single file mutation.

    The `diff_hash` field is the SHA-256 of `diff_unified` and acts as
    a tamper-proof seal. It is re-verified immediately before execution.
    """
    proposal_id: str
    user_id: str
    session_id: str
    tool_name: str
    target_path: str         # Fully resolved, jail-validated absolute path
    diff_unified: str        # Unified diff shown to user in the approval UI
    diff_hash: str           # SHA-256(diff_unified) — verified at execution
    scope_tokens: tuple[str, ...]
    risk_level: str
    expires_at: datetime
    agent_trace_id: str
    requires_mfa: bool

    @staticmethod
    def compute_hash(diff: str) -> str:
        return hashlib.sha256(diff.encode("utf-8")).hexdigest()

    def is_expired(self) -> bool:
        return datetime.now(timezone.utc) > self.expires_at

    def verify_integrity(self) -> None:
        """Raise ValueError if diff_hash doesn't match diff_unified."""
        expected = self.compute_hash(self.diff_unified)
        if not _constant_compare(self.diff_hash, expected):
            raise ValueError(
                f"TAMPER_DETECTED: proposal {self.proposal_id} diff_hash mismatch. "
                "Proposal may have been modified after creation."
            )


def _constant_compare(a: str, b: str) -> bool:
    """Constant-time string comparison to prevent timing attacks."""
    import hmac
    return hmac.compare_digest(a.encode(), b.encode())


# ---------------------------------------------------------------------------
# Write result
# ---------------------------------------------------------------------------
@dataclass
class WriteResult:
    proposal_id: str
    target_path: str
    bytes_written: int
    content_hash: str        # SHA-256 of file content after write
    snapshot_id: str
    audit_entry_id: str
