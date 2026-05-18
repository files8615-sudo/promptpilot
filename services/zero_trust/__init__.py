# services/zero_trust/__init__.py
"""
Zero-Trust Agent Execution Security Subsystem

Components:
  capability_broker  — Issues short-lived capability tokens scoped to session + task
  policy_engine      — Deny-by-default policy evaluation (DENY → REQUIRE → ALLOW)
  tool_auth          — Static per-tool authorization manifest
  output_validator   — Injection scan, sanitization, output hashing
  exec_gateway       — Secure execution gateway (8-stage pipeline)
  trust_engine       — Session trust scoring and behavioral anomaly detection
"""
from services.zero_trust.capability_broker import CapabilityBroker, CapabilityToken, get_broker
from services.zero_trust.policy_engine import PolicyEngine, PolicyContext, PolicyResult, get_policy_engine
from services.zero_trust.tool_auth import ToolAuth, TOOL_AUTH_MANIFEST, get_tool_auth
from services.zero_trust.output_validator import validate_output, validate_path, ValidationResult
from services.zero_trust.exec_gateway import SecureExecutionGateway, ToolRequest, ToolResult
from services.zero_trust.trust_engine import TrustEngine, TrustLevel, compute_trust_score

__all__ = [
    "CapabilityBroker", "CapabilityToken", "get_broker",
    "PolicyEngine", "PolicyContext", "PolicyResult", "get_policy_engine",
    "ToolAuth", "TOOL_AUTH_MANIFEST", "get_tool_auth",
    "validate_output", "validate_path", "ValidationResult",
    "SecureExecutionGateway", "ToolRequest", "ToolResult",
    "TrustEngine", "TrustLevel", "compute_trust_score",
]
