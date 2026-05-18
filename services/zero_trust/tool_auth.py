"""
services/zero_trust/tool_auth.py
=================================
Static per-tool authorization manifest.
Defines the minimum security requirements each tool must satisfy before execution.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import FrozenSet, Optional, List


@dataclass(frozen=True)
class ToolAuth:
    """Immutable authorization profile for a single tool."""
    capability: str                      # Required capability token entry
    path_scoped: bool                    # Must be jailed to workspace root
    network: bool                        # Allowed outbound network
    mfa_required: bool                   # JWT must carry mfa_verified claim
    trust_threshold: int                 # Minimum TrustScore (0–100)
    max_output_bytes: int                # Hard output size cap
    injection_scan: bool                 # Run injection detection on output
    requires_proposal: bool = False      # Must go through secure_edit workflow
    user_approval_required: bool = False # Requires explicit UI confirmation
    allowed_domains: tuple = ()          # Outbound domain allow-list (empty=all blocked)
    sandbox_level: str = "standard"      # "standard" | "maximum"


# ── Tool manifest (deny-by-default: tools not listed here are BLOCKED) ────────

TOOL_AUTH_MANIFEST: dict[str, ToolAuth] = {
    "file_read": ToolAuth(
        capability="file_read",
        path_scoped=True,
        network=False,
        mfa_required=False,
        trust_threshold=40,
        max_output_bytes=1_048_576,
        injection_scan=True,
    ),
    "file_list": ToolAuth(
        capability="file_read",
        path_scoped=True,
        network=False,
        mfa_required=False,
        trust_threshold=40,
        max_output_bytes=65_536,
        injection_scan=False,
    ),
    "file_patch": ToolAuth(
        capability="file_patch",
        path_scoped=True,
        network=False,
        mfa_required=False,
        trust_threshold=60,
        max_output_bytes=65_536,
        injection_scan=True,
        requires_proposal=True,
    ),
    "file_write": ToolAuth(
        capability="file_write",
        path_scoped=True,
        network=False,
        mfa_required=False,
        trust_threshold=60,
        max_output_bytes=65_536,
        injection_scan=True,
        requires_proposal=True,
    ),
    "file_delete": ToolAuth(
        capability="file_delete",
        path_scoped=True,
        network=False,
        mfa_required=True,
        trust_threshold=80,
        max_output_bytes=1_024,
        injection_scan=False,
        requires_proposal=True,
    ),
    "http_request": ToolAuth(
        capability="http_request",
        path_scoped=False,
        network=True,
        mfa_required=False,
        trust_threshold=80,
        max_output_bytes=524_288,
        injection_scan=True,
        user_approval_required=True,
        allowed_domains=(),  # Populated per-session from policy
    ),
    "shell_exec": ToolAuth(
        capability="shell_exec",
        path_scoped=True,
        network=False,
        mfa_required=True,
        trust_threshold=90,
        max_output_bytes=65_536,
        injection_scan=True,
        requires_proposal=True,
        sandbox_level="maximum",
    ),
    "ast_read": ToolAuth(
        capability="file_read",
        path_scoped=True,
        network=False,
        mfa_required=False,
        trust_threshold=40,
        max_output_bytes=524_288,
        injection_scan=False,
    ),
    "search_codebase": ToolAuth(
        capability="file_read",
        path_scoped=True,
        network=False,
        mfa_required=False,
        trust_threshold=40,
        max_output_bytes=524_288,
        injection_scan=True,
    ),
}


def get_tool_auth(tool_name: str) -> Optional[ToolAuth]:
    """Return the auth manifest for a tool, or None if the tool is unknown (blocked)."""
    return TOOL_AUTH_MANIFEST.get(tool_name)


def is_tool_registered(tool_name: str) -> bool:
    return tool_name in TOOL_AUTH_MANIFEST
