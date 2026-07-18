"""
services/zero_trust/capability_broker.py
=========================================
Agent Permission Broker — issues and verifies short-lived capability tokens.

Design:
- Tokens are HMAC-SHA256 signed, 5-minute TTL
- Bound to: session_id, workspace_root, task_hash, tenant_id
- JTI tracked in Redis to prevent replay attacks
- Capability set derived from task classification + trust score
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
import logging
from dataclasses import dataclass, asdict
from typing import List, Optional

logger = logging.getLogger(__name__)

from config.settings import get_settings

_BROKER_SECRET = get_settings().capability_broker_secret
_TOKEN_TTL_SECONDS = get_settings().capability_token_ttl

# Capabilities ordered by sensitivity (ascending)
ALL_CAPABILITIES = [
    "file_read",
    "file_patch",
    "file_write",
    "file_delete",
    "http_request",
    "shell_exec",
]


@dataclass
class CapabilityToken:
    jti: str
    iat: int
    exp: int
    session_id: str
    workspace: str
    task_hash: str
    capabilities: List[str]
    trust_score: int
    tenant_id: str
    sig: str = ""

    def is_expired(self) -> bool:
        return int(time.time()) >= self.exp

    def has_capability(self, cap: str) -> bool:
        return cap in self.capabilities

    def to_dict(self) -> dict:
        return asdict(self)


class CapabilityBroker:
    """
    Issues and verifies capability tokens.
    Requires a Redis client for JTI replay protection.
    """

    def __init__(self, redis_client=None):
        self._redis = redis_client
        if not _BROKER_SECRET:
            logger.warning(
                "CAPABILITY_BROKER_SECRET not set — tokens are insecure. "
                "Set this env var before production deployment."
            )

    # ── Issuance ─────────────────────────────────────────────────────────────

    def issue(
        self,
        *,
        session_id: str,
        workspace_root: str,
        task_description: str,
        tenant_id: str,
        trust_score: int,
        mfa_verified: bool,
        requested_capabilities: Optional[List[str]] = None,
    ) -> CapabilityToken:
        """
        Issue a capability token for an agent session.

        Args:
            session_id: Active session identifier
            workspace_root: Absolute path to workspace (used for path-jail)
            task_description: Natural-language task description (hashed, not stored)
            tenant_id: Organization / tenant identifier
            trust_score: Computed trust score (0–100)
            mfa_verified: Whether the user's JWT carries mfa_verified claim
            requested_capabilities: Agent-requested capabilities (may be reduced)
        """
        now = int(time.time())
        jti = str(uuid.uuid4())
        task_hash = hashlib.sha256(task_description.encode()).hexdigest()

        # Derive allowed capabilities from trust score + MFA status
        allowed = self._derive_capabilities(
            trust_score=trust_score,
            mfa_verified=mfa_verified,
            requested=requested_capabilities or [],
        )

        token = CapabilityToken(
            jti=jti,
            iat=now,
            exp=now + _TOKEN_TTL_SECONDS,
            session_id=session_id,
            workspace=workspace_root,
            task_hash=task_hash,
            capabilities=allowed,
            trust_score=trust_score,
            tenant_id=tenant_id,
        )
        token.sig = self._sign(token)

        logger.info(
            "capability_token_issued jti=%s session=%s caps=%s trust=%d",
            jti, session_id, allowed, trust_score,
        )
        return token

    # ── Verification ─────────────────────────────────────────────────────────

    def verify(
        self,
        token: CapabilityToken,
        *,
        session_id: str,
        workspace_root: str,
        required_capability: str,
    ) -> tuple[bool, str]:
        """
        Verify a capability token for a specific tool call.

        Returns:
            (valid: bool, reason: str)
        """
        # 1. Expiry
        if token.is_expired():
            return False, "capability_token_expired"

        # 2. Session binding
        if token.session_id != session_id:
            return False, "session_id_mismatch"

        # 3. Workspace binding
        if token.workspace != workspace_root:
            return False, "workspace_mismatch"

        # 4. Signature
        expected_sig = self._sign(token)
        if not hmac.compare_digest(token.sig, expected_sig):
            return False, "signature_invalid"

        # 5. Capability check
        if not token.has_capability(required_capability):
            return False, f"capability_not_granted:{required_capability}"

        # 6. Replay protection (Redis JTI check)
        if self._is_replayed(token.jti):
            return False, "jti_replay_detected"

        return True, "ok"

    def consume_jti(self, jti: str, ttl: int = _TOKEN_TTL_SECONDS) -> None:
        """Mark a JTI as seen (call after first successful use for one-time tokens)."""
        if self._redis:
            try:
                import asyncio
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    loop.create_task(self._redis.setex(f"zt:jti:{jti}", ttl, "1"))
                else:
                    asyncio.run(self._redis.setex(f"zt:jti:{jti}", ttl, "1"))
            except Exception as exc:
                logger.warning("JTI consume failed: %s", exc)

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _derive_capabilities(
        self,
        trust_score: int,
        mfa_verified: bool,
        requested: List[str],
    ) -> List[str]:
        """
        Grant capabilities based on trust score and MFA status.
        Never grant more than what was requested.
        """
        # Trust-based gate
        if trust_score >= 80 and mfa_verified:
            available = ALL_CAPABILITIES
        elif trust_score >= 60:
            available = ["file_read", "file_patch", "file_write", "ast_read", "search_codebase"]
        elif trust_score >= 40:
            available = ["file_read", "ast_read", "search_codebase"]
        else:
            available = []  # Quarantine — no capabilities

        # Intersection: grant only what was requested AND is available
        if requested:
            return [c for c in requested if c in available]
        return available

    def _sign(self, token: CapabilityToken) -> str:
        payload = json.dumps({
            "jti": token.jti,
            "iat": token.iat,
            "exp": token.exp,
            "session_id": token.session_id,
            "workspace": token.workspace,
            "task_hash": token.task_hash,
            "capabilities": sorted(token.capabilities),
            "trust_score": token.trust_score,
            "tenant_id": token.tenant_id,
        }, sort_keys=True)
        return hmac.new(
            _BROKER_SECRET.encode() if _BROKER_SECRET else (_ for _ in ()).throw(
                RuntimeError("CAPABILITY_BROKER_SECRET not set — refusing to sign capability token.")
            ),
            payload.encode(),
            hashlib.sha256,
        ).hexdigest()

    def _is_replayed(self, jti: str) -> bool:
        if not self._redis:
            return False
        try:
            import asyncio
            loop = asyncio.get_event_loop()
            if loop.is_running():
                # Can't await here — use synchronous pipeline
                return False  # Async check handled separately
            result = asyncio.run(self._redis.exists(f"zt:jti:{jti}"))
            return bool(result)
        except Exception:
            return False


# ── Module-level singleton (lazy init) ───────────────────────────────────────
_broker: Optional[CapabilityBroker] = None


def get_broker(redis_client=None) -> CapabilityBroker:
    global _broker
    if _broker is None:
        _broker = CapabilityBroker(redis_client=redis_client)
    return _broker
