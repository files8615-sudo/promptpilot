"""
services/zero_trust/trust_engine.py
======================================
Trust Score Engine — computes and updates per-session trust scores.

Score components:
  base_identity_score  [0–40]  JWT strength (MFA +20, token age <1h +20)
  behavior_score       [0–40]  Request pattern health
  anomaly_penalty      [0–80]  Deducted on security events

Thresholds:
  TRUSTED     >= 80
  ELEVATED    60–79
  RESTRICTED  40–59
  QUARANTINE  < 40
"""
from __future__ import annotations

import logging
import time
from enum import Enum
from typing import Optional

logger = logging.getLogger(__name__)


class TrustLevel(str, Enum):
    TRUSTED     = "TRUSTED"
    ELEVATED    = "ELEVATED"
    RESTRICTED  = "RESTRICTED"
    QUARANTINE  = "QUARANTINE"


TRUST_THRESHOLDS = {
    TrustLevel.TRUSTED:     80,
    TrustLevel.ELEVATED:    60,
    TrustLevel.RESTRICTED:  40,
    TrustLevel.QUARANTINE:  0,
}


def compute_trust_score(
    *,
    mfa_verified: bool,
    token_issued_at: int,
    recent_policy_violations: int = 0,
    recent_path_traversal_attempts: int = 0,
    recent_replay_attempts: int = 0,
    successful_tool_calls: int = 0,
    failed_tool_calls: int = 0,
) -> int:
    """
    Compute a trust score (0–100) for a session.

    Args:
        mfa_verified: Whether the JWT carries mfa_verified claim
        token_issued_at: Unix timestamp of JWT issuance
        recent_policy_violations: Policy violations in last 5 min
        recent_path_traversal_attempts: Path traversal blocks in last 5 min
        recent_replay_attempts: Replay attack attempts in last 5 min
        successful_tool_calls: Recent successful tool executions
        failed_tool_calls: Recent failed tool executions
    """
    score = 0

    # ── Base identity score (0–40) ────────────────────────────────────────────
    if mfa_verified:
        score += 20
    token_age_seconds = int(time.time()) - token_issued_at
    if token_age_seconds < 3600:   # Token issued within last hour
        score += 20
    elif token_age_seconds < 7200:
        score += 10

    # ── Behavioral score (0–40) ───────────────────────────────────────────────
    total_calls = successful_tool_calls + failed_tool_calls
    if total_calls > 0:
        success_rate = successful_tool_calls / total_calls
        score += int(success_rate * 40)

    # ── Anomaly penalties ─────────────────────────────────────────────────────
    score -= min(recent_policy_violations * 15, 45)
    score -= min(recent_path_traversal_attempts * 20, 40)
    score -= min(recent_replay_attempts * 40, 80)

    final = max(0, min(100, score))
    logger.debug("trust_score_computed score=%d mfa=%s violations=%d",
                 final, mfa_verified, recent_policy_violations)
    return final


def get_trust_level(score: int) -> TrustLevel:
    if score >= TRUST_THRESHOLDS[TrustLevel.TRUSTED]:
        return TrustLevel.TRUSTED
    elif score >= TRUST_THRESHOLDS[TrustLevel.ELEVATED]:
        return TrustLevel.ELEVATED
    elif score >= TRUST_THRESHOLDS[TrustLevel.RESTRICTED]:
        return TrustLevel.RESTRICTED
    return TrustLevel.QUARANTINE


class TrustEngine:
    """
    Stateful trust engine backed by Redis for session-level trust tracking.
    """

    def __init__(self, redis_client=None):
        self._redis = redis_client

    async def get_score(self, session_id: str, jwt_payload: dict) -> int:
        """Compute and cache trust score for a session."""
        violations        = await self._get_counter(session_id, "policy_violations")
        traversals        = await self._get_counter(session_id, "path_traversals")
        replays           = await self._get_counter(session_id, "replay_attempts")
        successes         = await self._get_counter(session_id, "tool_successes")
        failures          = await self._get_counter(session_id, "tool_failures")

        score = compute_trust_score(
            mfa_verified=bool(jwt_payload.get("mfa_verified")),
            token_issued_at=jwt_payload.get("iat", int(time.time())),
            recent_policy_violations=violations,
            recent_path_traversal_attempts=traversals,
            recent_replay_attempts=replays,
            successful_tool_calls=successes,
            failed_tool_calls=failures,
        )

        level = get_trust_level(score)
        if level == TrustLevel.QUARANTINE:
            logger.warning("session_quarantined session=%s score=%d", session_id, score)

        return score

    async def record_violation(self, session_id: str, violation_type: str) -> None:
        """Record a security event — decrements trust on next score computation."""
        counter_map = {
            "policy_violation":    "policy_violations",
            "path_traversal":      "path_traversals",
            "replay_attempt":      "replay_attempts",
            "tool_failure":        "tool_failures",
        }
        key = counter_map.get(violation_type, "policy_violations")
        await self._increment(session_id, key, ttl=300)  # 5-min sliding window

    async def record_success(self, session_id: str) -> None:
        await self._increment(session_id, "tool_successes", ttl=300)

    async def _get_counter(self, session_id: str, key: str) -> int:
        if not self._redis:
            return 0
        try:
            val = await self._redis.get(f"zt:trust:{session_id}:{key}")
            return int(val) if val else 0
        except Exception:
            return 0

    async def _increment(self, session_id: str, key: str, ttl: int = 300) -> None:
        if not self._redis:
            return
        try:
            redis_key = f"zt:trust:{session_id}:{key}"
            await self._redis.incr(redis_key)
            await self._redis.expire(redis_key, ttl)
        except Exception as exc:
            logger.warning("trust_counter_update_failed session=%s key=%s: %s",
                           session_id, key, exc)
