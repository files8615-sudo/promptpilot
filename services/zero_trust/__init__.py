"""
Zero-Trust Agent Execution Security Subsystem

Components (P0–P3):
  capability_broker  — HMAC-signed capability tokens (session + task + workspace scoped)
  policy_engine      — Deny-by-default policy (DENY → REQUIRE → implicit ALLOW)
  tool_auth          — Static per-tool authorization manifest
  output_validator   — Injection scan, sanitization, output hashing
  exec_gateway       — Secure 8-stage execution pipeline
  sandbox            — Subprocess runner with resource limits + seccomp (Linux)
  trust_engine       — Session trust scoring + behavioral anomaly tracking
  attestation        — HMAC-signed append-only invocation records (Redis + Postgres)
  context_guard      — RAG/memory poisoning detection + ContextWindowMonitor
  rollback           — LIFO session rollback coordinator (file + memory)
"""
from services.zero_trust.capability_broker import CapabilityBroker, CapabilityToken, get_broker
from services.zero_trust.policy_engine import (
    PolicyEngine, PolicyContext, PolicyResult, get_policy_engine,
)
from services.zero_trust.tool_auth import ToolAuth, TOOL_AUTH_MANIFEST, get_tool_auth
from services.zero_trust.output_validator import validate_output, validate_path, ValidationResult
from services.zero_trust.exec_gateway import SecureExecutionGateway, ToolRequest, ToolResult
from services.zero_trust.sandbox import SandboxRunner, SandboxResult, apply_seccomp_filter
from services.zero_trust.trust_engine import TrustEngine, TrustLevel, compute_trust_score
from services.zero_trust.attestation import AttestationService, AttestationRecord, build_attestation
from services.zero_trust.context_guard import (
    ContextGuard, ContextChunk, GuardResult, ContextWindowMonitor,
)
from services.zero_trust.rollback import (
    SessionRollbackCoordinator, RollbackEntry, RollbackResult,
)

__all__ = [
    # P0
    "CapabilityBroker", "CapabilityToken", "get_broker",
    "PolicyEngine", "PolicyContext", "PolicyResult", "get_policy_engine",
    "ToolAuth", "TOOL_AUTH_MANIFEST", "get_tool_auth",
    # P1
    "validate_output", "validate_path", "ValidationResult",
    "SecureExecutionGateway", "ToolRequest", "ToolResult",
    "SandboxRunner", "SandboxResult", "apply_seccomp_filter",
    # P2
    "TrustEngine", "TrustLevel", "compute_trust_score",
    "AttestationService", "AttestationRecord", "build_attestation",
    "ContextGuard", "ContextChunk", "GuardResult", "ContextWindowMonitor",
    # P3
    "SessionRollbackCoordinator", "RollbackEntry", "RollbackResult",
]

