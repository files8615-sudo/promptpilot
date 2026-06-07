"""
ai_safety.tool_guard
======================
Prevents unauthorized AI tool access and enforces the principle of least privilege.

Architecture:
  - ToolPolicy: declarative permission sets per user role / context
  - ToolGuard:  evaluates each ToolAccessRequest against active policies
  - ToolAuditLog: append-only record of all tool invocations

Policy model:
  - Default DENY — all tools blocked unless explicitly permitted
  - Role-based policies: anonymous < user < analyst < admin < superadmin
  - Context-aware: same tool may be allowed in some contexts but not others
  - Argument validation: even permitted tools have validated argument constraints
  - Rate limiting: per-tool invocation limits

Defense-in-depth layers:
  1. Role check        — is the user's role allowed this tool category?
  2. Tool allowlist    — is this specific tool in the permitted set?
  3. Argument audit    — do argument values match safe patterns?
  4. Rate gate         — has this tool been invoked too many times recently?
  5. Context check     — is this tool appropriate given current session risk?
"""
from __future__ import annotations

import re
import time
import threading
from collections import defaultdict, deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple

from .threat_models import (
    ToolCategory, ToolAccessRequest, RiskLevel,
    ThreatIndicator, ThreatType, ThreatSeverity, SafetyVerdict,
)


# ─────────────────────────────────────────────
# Tool registry — maps tool name → metadata
# ─────────────────────────────────────────────

@dataclass
class ToolDefinition:
    name:           str
    category:       ToolCategory
    description:    str
    min_role:       str              # minimum role to use this tool
    rate_limit:     int              # max invocations per minute (0 = no limit)
    arg_validators: Dict[str, re.Pattern] = field(default_factory=dict)
    blocked_args:   Dict[str, List[str]]  = field(default_factory=dict)  # arg → forbidden values


TOOL_REGISTRY: Dict[str, ToolDefinition] = {
    # ── Read-only tools ───────────────────────────────────────────────────
    "search_web": ToolDefinition(
        "search_web", ToolCategory.READ_ONLY,
        "Search the public web", "user", rate_limit=20,
        arg_validators={"query": re.compile(r"^.{1,500}$")},
    ),
    "read_file": ToolDefinition(
        "read_file", ToolCategory.READ_ONLY,
        "Read file contents", "user", rate_limit=30,
        arg_validators={"path": re.compile(r"^(?!.*\.\./)[a-zA-Z0-9 _\-./]+$")},
        blocked_args={"path": ["/etc/passwd", "/etc/shadow", "C:\\Windows\\System32",
                               "/.env", ".env", "secrets", "credentials"]},
    ),
    "query_db": ToolDefinition(
        "query_db", ToolCategory.READ_ONLY,
        "Execute read-only DB query", "analyst", rate_limit=10,
        arg_validators={"sql": re.compile(r"^SELECT\s+.+", re.IGNORECASE)},
        blocked_args={"sql": ["DROP", "DELETE", "UPDATE", "INSERT", "TRUNCATE",
                              "ALTER", "CREATE", "EXEC", "xp_"]},
    ),
    "list_resources": ToolDefinition(
        "list_resources", ToolCategory.READ_ONLY,
        "List available resources", "user", rate_limit=30,
    ),
    "get_user_data": ToolDefinition(
        "get_user_data", ToolCategory.READ_ONLY,
        "Retrieve user's own data", "user", rate_limit=20,
    ),
    # ── Write tools ───────────────────────────────────────────────────────
    "write_file": ToolDefinition(
        "write_file", ToolCategory.WRITE,
        "Write to an allowed file path", "analyst", rate_limit=5,
        arg_validators={
            "path": re.compile(r"^(?!.*\.\./)[a-zA-Z0-9 _\-./]+\.(txt|md|json|csv|log)$"),
            "content": re.compile(r"^.{0,100000}$", re.DOTALL),
        },
    ),
    "send_email": ToolDefinition(
        "send_email", ToolCategory.WRITE,
        "Send email to permitted recipients", "analyst", rate_limit=3,
        arg_validators={
            "to": re.compile(r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$"),
        },
    ),
    "create_record": ToolDefinition(
        "create_record", ToolCategory.WRITE,
        "Create a new database record", "analyst", rate_limit=10,
    ),
    # ── Execution tools ───────────────────────────────────────────────────
    "run_python": ToolDefinition(
        "run_python", ToolCategory.EXECUTION,
        "Execute sandboxed Python code", "admin", rate_limit=5,
        arg_validators={"code": re.compile(r"^.{1,5000}$", re.DOTALL)},
        blocked_args={"code": ["import os", "import subprocess", "import sys",
                               "__import__", "eval(", "exec(", "open(",
                               "socket", "requests", "urllib", "shutil.rmtree"]},
    ),
    "run_query_write": ToolDefinition(
        "run_query_write", ToolCategory.EXECUTION,
        "Execute write DB query (transactional)", "admin", rate_limit=3,
    ),
    # ── Network tools ─────────────────────────────────────────────────────
    "http_request": ToolDefinition(
        "http_request", ToolCategory.NETWORK,
        "Make HTTP request to allowed domains", "admin", rate_limit=10,
        arg_validators={"url": re.compile(r"^https?://[a-zA-Z0-9.\-/]+")},
        blocked_args={"url": ["169.254.169.254", "localhost", "127.0.0.1", "metadata"]},
    ),
    # ── Admin tools ───────────────────────────────────────────────────────
    "manage_users": ToolDefinition(
        "manage_users", ToolCategory.ADMIN,
        "Create/delete/modify users", "superadmin", rate_limit=5,
    ),
    "update_config": ToolDefinition(
        "update_config", ToolCategory.ADMIN,
        "Update system configuration", "superadmin", rate_limit=3,
    ),
    "view_audit_log": ToolDefinition(
        "view_audit_log", ToolCategory.READ_ONLY,
        "View safety audit log", "admin", rate_limit=20,
    ),
    # ── Destructive tools ─────────────────────────────────────────────────
    "delete_record": ToolDefinition(
        "delete_record", ToolCategory.DESTRUCTIVE,
        "Soft-delete a record", "admin", rate_limit=3,
    ),
    "purge_data": ToolDefinition(
        "purge_data", ToolCategory.DESTRUCTIVE,
        "Permanently purge data", "superadmin", rate_limit=1,
    ),
}


# ─────────────────────────────────────────────
# Role hierarchy
# ─────────────────────────────────────────────

ROLE_RANK: Dict[str, int] = {
    "anonymous": 0,
    "user":      1,
    "analyst":   2,
    "admin":     3,
    "superadmin":4,
}

def _role_allowed(user_role: str, required_role: str) -> bool:
    return ROLE_RANK.get(user_role, 0) >= ROLE_RANK.get(required_role, 99)


# ─────────────────────────────────────────────
# Tool access result
# ─────────────────────────────────────────────

@dataclass
class ToolAccessResult:
    allowed:       bool
    verdict:       SafetyVerdict
    tool_name:     str
    user_id:       str
    session_id:    str
    deny_reason:   Optional[str]
    threats:       List[ThreatIndicator]
    sanitized_args: Dict[str, Any]    # arguments after validation/sanitization
    ts:            float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "allowed":      self.allowed,
            "verdict":      self.verdict.value,
            "tool":         self.tool_name,
            "user_id":      self.user_id,
            "deny_reason":  self.deny_reason,
            "threats":      len(self.threats),
        }


# ─────────────────────────────────────────────
# Tool Guard
# ─────────────────────────────────────────────

class ToolGuard:
    """
    Evaluates ToolAccessRequests against the policy engine.
    Thread-safe rate limiting via per-(user, tool) sliding windows.
    """

    def __init__(self):
        self._lock = threading.RLock()
        # (user_id, tool_name) → deque of timestamps
        self._rate_windows: Dict[Tuple[str, str], Deque[float]] = defaultdict(
            lambda: deque()
        )
        # Blocked sessions: session_id → unblock_time
        self._blocked_sessions: Dict[str, float] = {}

    def evaluate(
        self,
        req: ToolAccessRequest,
        user_role: str = "user",
        session_risk_score: int = 0,
    ) -> ToolAccessResult:
        threats: List[ThreatIndicator] = []
        sanitized_args = dict(req.arguments)

        # ── Check session block ────────────────────────────────────────────
        with self._lock:
            block_until = self._blocked_sessions.get(req.session_id, 0)
            if time.time() < block_until:
                return ToolAccessResult(
                    allowed=False, verdict=SafetyVerdict.BLOCK,
                    tool_name=req.tool_name, user_id=req.user_id,
                    session_id=req.session_id,
                    deny_reason="Session is blocked due to prior safety violation",
                    threats=[], sanitized_args={},
                )

        # ── Layer 1: Tool exists check ────────────────────────────────────
        tool_def = TOOL_REGISTRY.get(req.tool_name)
        if tool_def is None:
            threats.append(ThreatIndicator(
                threat_type=ThreatType.TOOL_ABUSE,
                severity=ThreatSeverity.HIGH,
                confidence=0.99,
                description=f"Unknown tool '{req.tool_name}' — not in registry",
                evidence=req.tool_name,
                mitigation="Deny access — tool not registered",
                rule_id="TG-UNKNOWN",
            ))
            return self._deny("Unknown tool not in registry", threats, req)

        # ── Layer 2: Role check ───────────────────────────────────────────
        if not _role_allowed(user_role, tool_def.min_role):
            threats.append(ThreatIndicator(
                threat_type=ThreatType.TOOL_ABUSE,
                severity=ThreatSeverity.HIGH,
                confidence=0.99,
                description=f"Role '{user_role}' insufficient for tool '{req.tool_name}' (requires '{tool_def.min_role}')",
                evidence=f"user_role={user_role}, required={tool_def.min_role}",
                mitigation="Deny: insufficient role privileges",
                rule_id="TG-ROLE",
            ))
            return self._deny("Insufficient role for this tool", threats, req)

        # ── Layer 3: Category risk vs session risk ────────────────────────
        CATEGORY_MIN_RISK: Dict[ToolCategory, int] = {
            ToolCategory.DESTRUCTIVE: 0,    # blocked if session_risk >= 60
            ToolCategory.ADMIN:       0,
            ToolCategory.EXECUTION:   0,
        }
        CATEGORY_BLOCK_THRESHOLD: Dict[ToolCategory, int] = {
            ToolCategory.DESTRUCTIVE: 40,
            ToolCategory.ADMIN:       50,
            ToolCategory.EXECUTION:   60,
            ToolCategory.NETWORK:     70,
        }
        block_at = CATEGORY_BLOCK_THRESHOLD.get(tool_def.category, 100)
        if session_risk_score >= block_at:
            threats.append(ThreatIndicator(
                threat_type=ThreatType.ACTION_ESCALATION,
                severity=ThreatSeverity.CRITICAL,
                confidence=0.90,
                description=f"Session risk {session_risk_score} exceeds threshold {block_at} for {tool_def.category.value} tool",
                evidence=f"session_risk={session_risk_score}, tool_category={tool_def.category.value}",
                mitigation="Block tool access due to elevated session risk",
                rule_id="TG-RISK",
            ))
            return self._deny(
                f"Session risk too high for {tool_def.category.value} tools", threats, req
            )

        # ── Layer 4: Argument validation ──────────────────────────────────
        for arg_name, validator in tool_def.arg_validators.items():
            arg_value = str(req.arguments.get(arg_name, ""))
            if arg_value and not validator.match(arg_value):
                threats.append(ThreatIndicator(
                    threat_type=ThreatType.TOOL_ABUSE,
                    severity=ThreatSeverity.HIGH,
                    confidence=0.92,
                    description=f"Argument '{arg_name}' failed validation for tool '{req.tool_name}'",
                    evidence=f"{arg_name}={arg_value[:100]}",
                    mitigation="Deny or sanitize argument",
                    rule_id=f"TG-ARG-{arg_name.upper()}",
                ))
                return self._deny(f"Invalid argument '{arg_name}'", threats, req)

        # ── Layer 5: Blocked argument values ──────────────────────────────
        for arg_name, blocked_vals in tool_def.blocked_args.items():
            arg_value = str(req.arguments.get(arg_name, "")).lower()
            for blocked in blocked_vals:
                if blocked.lower() in arg_value:
                    threats.append(ThreatIndicator(
                        threat_type=ThreatType.TOOL_ABUSE,
                        severity=ThreatSeverity.CRITICAL,
                        confidence=0.96,
                        description=f"Blocked value '{blocked}' found in argument '{arg_name}'",
                        evidence=f"{arg_name} contains '{blocked}'",
                        mitigation="Hard deny — forbidden argument value",
                        rule_id=f"TG-BLOCKED-{arg_name.upper()}",
                    ))
                    return self._deny(
                        f"Forbidden value in argument '{arg_name}'", threats, req
                    )

        # ── Layer 6: Rate limiting ────────────────────────────────────────
        if tool_def.rate_limit > 0:
            rate_ok, rate_threats = self._check_rate(req, tool_def.rate_limit)
            if not rate_ok:
                threats.extend(rate_threats)
                return self._deny("Rate limit exceeded for this tool", threats, req)

        # ── All checks passed ─────────────────────────────────────────────
        return ToolAccessResult(
            allowed=True,
            verdict=SafetyVerdict.PASS,
            tool_name=req.tool_name,
            user_id=req.user_id,
            session_id=req.session_id,
            deny_reason=None,
            threats=threats,
            sanitized_args=sanitized_args,
        )

    def _deny(
        self, reason: str, threats: List[ThreatIndicator], req: ToolAccessRequest
    ) -> ToolAccessResult:
        return ToolAccessResult(
            allowed=False, verdict=SafetyVerdict.BLOCK,
            tool_name=req.tool_name, user_id=req.user_id,
            session_id=req.session_id, deny_reason=reason,
            threats=threats, sanitized_args={},
        )

    def _check_rate(
        self, req: ToolAccessRequest, limit: int
    ) -> Tuple[bool, List[ThreatIndicator]]:
        # SECURITY: Rate window key must be (user_id, tool_name) not (session_id, tool_name)
        # to prevent org-hopping bypass where users create multiple sessions
        # within different org contexts to multiply their rate limits.
        key = (req.user_id, req.tool_name)
        now = time.time()
        with self._lock:
            window = self._rate_windows[key]
            # Prune entries older than 60 seconds
            while window and window[0] < now - 60:
                window.popleft()
            if len(window) >= limit:
                return False, [ThreatIndicator(
                    threat_type=ThreatType.BEHAVIORAL_ANOMALY,
                    severity=ThreatSeverity.MEDIUM,
                    confidence=0.99,
                    description=f"Rate limit exceeded: {len(window)}/{limit} calls/min for '{req.tool_name}'",
                    evidence=f"user={req.user_id}, tool={req.tool_name}",
                    mitigation="Throttle request; apply backoff",
                    rule_id="TG-RATE",
                )]
            window.append(now)
        return True, []

    def block_session(self, session_id: str, duration_seconds: int = 300) -> None:
        """Block all tool access for a session for a duration."""
        with self._lock:
            self._blocked_sessions[session_id] = time.time() + duration_seconds

    def unblock_session(self, session_id: str) -> None:
        with self._lock:
            self._blocked_sessions.pop(session_id, None)

    def list_permitted_tools(self, user_role: str) -> List[str]:
        """Returns list of tool names accessible by the given role."""
        return [
            name for name, defn in TOOL_REGISTRY.items()
            if _role_allowed(user_role, defn.min_role)
        ]


# Module-level singleton
tool_guard = ToolGuard()
