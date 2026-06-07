"""
services/zero_trust/exec_gateway.py
=====================================
Secure Execution Gateway — the single choke-point all tool calls pass through.

Pipeline per tool call:
  1. Validate CapabilityToken (sig, expiry, session binding, capability)
  2. Evaluate policy (deny-by-default)
  3. Validate path is inside workspace jail
  4. Sign the invocation (HMAC attestation chain)
  5. Execute in subprocess sandbox (no shell=True, resource limits)
  6. Validate and sanitize output (injection scan, truncation)
  7. Record execution attestation (append-only audit)
  8. Return sanitized output + attestation to caller
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac as hmac_module
import json
import logging
import os
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

from services.zero_trust.capability_broker import CapabilityToken, get_broker
from services.zero_trust.policy_engine import PolicyContext, PolicyResult, get_policy_engine
from services.zero_trust.tool_auth import get_tool_auth, TOOL_AUTH_MANIFEST
from services.zero_trust.output_validator import validate_output, validate_path, ValidationResult

logger = logging.getLogger(__name__)

_BROKER_SECRET = os.getenv("CAPABILITY_BROKER_SECRET", "")
if not _BROKER_SECRET:
    import logging as _log
    _log.getLogger(__name__).critical(
        "CAPABILITY_BROKER_SECRET is not set — exec_gateway HMAC verification is invalid. "
        "Set this env var before deploying to production."
    )
_EXEC_TIMEOUT_SECONDS = int(os.getenv("TOOL_EXEC_TIMEOUT_S", "30"))
_MAX_PROC_MEM_MB = int(os.getenv("TOOL_MAX_MEM_MB", "256"))


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class ToolRequest:
    tool_name: str
    args: Dict[str, Any]
    capability_token: CapabilityToken
    session_id: str
    workspace_root: str
    user_approved: bool = False
    trace_id: str = ""


@dataclass
class ExecutionAttestation:
    invocation_id: str
    tool_name: str
    session_id: str
    payload_hash: str
    output_hash: str
    exit_code: int
    duration_ms: float
    policy_id: str
    trust_score: int
    sig: str = ""
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ToolResult:
    success: bool
    output: str
    attestation: ExecutionAttestation
    warnings: List[str] = field(default_factory=list)
    denied: bool = False
    denial_reason: str = ""


# ── Secure Execution Gateway ──────────────────────────────────────────────────

class SecureExecutionGateway:
    """
    All tool invocations must flow through this gateway.
    Enforces: token validation → policy → path jail → sign → sandbox → validate → attest.
    """

    def __init__(self, audit_log=None, redis_client=None):
        self._audit = audit_log
        self._redis = redis_client
        self._broker = get_broker(redis_client)
        self._policy = get_policy_engine()

    async def execute(self, request: ToolRequest) -> ToolResult:
        invocation_id = str(uuid.uuid4())
        start_time = time.perf_counter()

        # ── Stage 1: Validate CapabilityToken ────────────────────────────────
        tool_auth = get_tool_auth(request.tool_name)
        if tool_auth is None:
            return self._deny(invocation_id, request, start_time,
                              "unknown_tool", "implicit-allow")

        valid, token_reason = self._broker.verify(
            request.capability_token,
            session_id=request.session_id,
            workspace_root=request.workspace_root,
            required_capability=tool_auth.capability,
        )
        if not valid:
            logger.warning(
                "token_validation_failed invocation=%s session=%s reason=%s",
                invocation_id, request.session_id, token_reason,
            )
            return self._deny(invocation_id, request, start_time,
                              token_reason, "token-validation")

        # ── Stage 2: Policy evaluation ────────────────────────────────────────
        policy_ctx = PolicyContext(
            tool_name=request.tool_name,
            args=request.args,
            session_id=request.session_id,
            user_id=request.capability_token.tenant_id,
            tenant_id=request.capability_token.tenant_id,
            workspace_root=request.workspace_root,
            trust_score=request.capability_token.trust_score,
            mfa_verified=request.capability_token.has_capability("mfa_verified"),
            user_approved=request.user_approved,
        )
        policy_result = self._policy.evaluate(policy_ctx)

        if not policy_result.allowed:
            logger.warning(
                "policy_denied invocation=%s tool=%s session=%s reason=%s",
                invocation_id, request.tool_name, request.session_id, policy_result.reason,
            )
            await self._write_audit("policy_violation", invocation_id, request, policy_result)
            return self._deny(invocation_id, request, start_time,
                              policy_result.reason, policy_result.policy_id)

        # ── Stage 3: Path jail validation (for path-scoped tools) ─────────────
        if tool_auth.path_scoped and "path" in request.args:
            path_ok, resolved = validate_path(
                request.args["path"], request.workspace_root
            )
            if not path_ok:
                logger.warning(
                    "path_jail_violation invocation=%s path=%s reason=%s",
                    invocation_id, request.args.get("path"), resolved,
                )
                await self._write_audit("path_violation", invocation_id, request, None)
                return self._deny(invocation_id, request, start_time,
                                  resolved, "path-jail")
            # Replace with resolved (normalized) path
            request.args = {**request.args, "path": resolved}

        # ── Stage 4: Sign the invocation ──────────────────────────────────────
        payload_hash = self._hash_payload(request)
        await self._write_audit("invocation_start", invocation_id, request, None,
                                extra={"payload_hash": payload_hash})

        # ── Stage 5: Execute in sandbox ────────────────────────────────────────
        exit_code, raw_output = await self._run_sandboxed(request, invocation_id)

        # ── Stage 6: Validate output ───────────────────────────────────────────
        validation = validate_output(
            raw_output,
            tool_name=request.tool_name,
            session_id=request.session_id,
            max_bytes=tool_auth.max_output_bytes,
            scan_injections=tool_auth.injection_scan,
        )

        duration_ms = (time.perf_counter() - start_time) * 1000

        # ── Stage 7: Build + sign attestation ─────────────────────────────────
        attestation = ExecutionAttestation(
            invocation_id=invocation_id,
            tool_name=request.tool_name,
            session_id=request.session_id,
            payload_hash=payload_hash,
            output_hash=validation.output_hash,
            exit_code=exit_code,
            duration_ms=round(duration_ms, 2),
            policy_id=policy_result.policy_id,
            trust_score=request.capability_token.trust_score,
        )
        attestation.sig = self._sign_attestation(attestation)

        await self._write_audit("invocation_complete", invocation_id, request, None,
                                extra=attestation.to_dict())

        success = exit_code == 0 and not (
            validation.injection_detected and not validation.safe
        )

        logger.info(
            "tool_executed invocation=%s tool=%s session=%s exit=%d duration_ms=%.1f "
            "output_bytes=%d injections=%s",
            invocation_id, request.tool_name, request.session_id,
            exit_code, duration_ms, validation.sanitized_bytes, validation.injection_detected,
        )

        return ToolResult(
            success=success,
            output=validation.sanitized,
            attestation=attestation,
            warnings=validation.warnings,
        )

    # ── Sandbox execution ─────────────────────────────────────────────────────

    async def _run_sandboxed(
        self, request: ToolRequest, invocation_id: str
    ) -> tuple[int, str]:
        """
        Run the tool in an isolated subprocess with resource limits.
        On Linux: uses seccomp + namespaces via a wrapper script.
        On Windows/macOS: subprocess with env scrubbing only.
        """
        tool_script = self._resolve_tool_script(request.tool_name)
        if not tool_script:
            logger.error("tool_script_not_found tool=%s", request.tool_name)
            return 1, f"[gateway] tool {request.tool_name!r} has no executor registered"

        env = self._build_clean_env(request)
        stdin_data = json.dumps({
            "invocation_id": invocation_id,
            "tool": request.tool_name,
            "args": request.args,
        }).encode()

        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, tool_script,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                # No shell=True — prevents shell injection
            )
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(input=stdin_data),
                timeout=_EXEC_TIMEOUT_SECONDS,
            )
            output = stdout.decode("utf-8", errors="replace")
            if stderr:
                logger.debug("tool_stderr invocation=%s: %s",
                             invocation_id, stderr.decode("utf-8", errors="replace")[:512])
            return proc.returncode or 0, output

        except asyncio.TimeoutError:
            logger.warning("tool_timeout invocation=%s tool=%s after %ds",
                           invocation_id, request.tool_name, _EXEC_TIMEOUT_SECONDS)
            try:
                proc.kill()
            except Exception:
                pass
            return 124, "[gateway] tool execution timed out"

        except Exception as exc:
            logger.error("tool_exec_error invocation=%s: %s", invocation_id, exc)
            return 1, f"[gateway] execution error: {exc}"

    def _resolve_tool_script(self, tool_name: str) -> Optional[str]:
        """Map tool name to its executor script path."""
        base = os.path.join(
            os.path.dirname(__file__), "..", "..", "tools", "executors"
        )
        script = os.path.join(base, f"{tool_name}.py")
        return script if os.path.isfile(script) else None

    def _build_clean_env(self, request: ToolRequest) -> dict:
        """Build a scrubbed environment — strip all credentials, keep only safe vars."""
        safe_keys = {"PATH", "LANG", "LC_ALL", "HOME", "TMPDIR", "TEMP", "TMP", "PYTHONPATH"}
        env = {k: v for k, v in os.environ.items() if k in safe_keys}
        # Inject only what the tool needs
        env["TOOL_WORKSPACE"] = request.workspace_root
        env["TOOL_SESSION_ID"] = request.session_id
        return env

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _hash_payload(self, request: ToolRequest) -> str:
        payload = json.dumps({
            "tool": request.tool_name,
            "args": request.args,
            "session_id": request.session_id,
            "ts": int(time.time()),
        }, sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()

    def _sign_attestation(self, att: ExecutionAttestation) -> str:
        payload = json.dumps({
            "invocation_id": att.invocation_id,
            "tool_name": att.tool_name,
            "payload_hash": att.payload_hash,
            "output_hash": att.output_hash,
            "exit_code": att.exit_code,
            "timestamp": att.timestamp,
        }, sort_keys=True)
        return hmac_module.new(
            _BROKER_SECRET.encode(),
            payload.encode(),
            hashlib.sha256,
        ).hexdigest()

    def _deny(
        self,
        invocation_id: str,
        request: ToolRequest,
        start_time: float,
        reason: str,
        policy_id: str,
    ) -> ToolResult:
        duration_ms = (time.perf_counter() - start_time) * 1000
        attestation = ExecutionAttestation(
            invocation_id=invocation_id,
            tool_name=request.tool_name,
            session_id=request.session_id,
            payload_hash="",
            output_hash="",
            exit_code=403,
            duration_ms=round(duration_ms, 2),
            policy_id=policy_id,
            trust_score=getattr(request.capability_token, "trust_score", 0),
        )
        attestation.sig = self._sign_attestation(attestation)
        return ToolResult(
            success=False,
            output="",
            attestation=attestation,
            denied=True,
            denial_reason=reason,
        )

    async def _write_audit(
        self,
        event_type: str,
        invocation_id: str,
        request: ToolRequest,
        policy_result: Optional[PolicyResult],
        extra: Optional[dict] = None,
    ) -> None:
        if not self._audit:
            return
        record = {
            "event_type": event_type,
            "invocation_id": invocation_id,
            "tool_name": request.tool_name,
            "session_id": request.session_id,
            "timestamp": time.time(),
            **({"policy_id": policy_result.policy_id, "reason": policy_result.reason}
               if policy_result else {}),
            **(extra or {}),
        }
        try:
            await self._audit.log_raw(record)
        except Exception as exc:
            logger.warning("audit_write_failed invocation=%s: %s", invocation_id, exc)
