"""
Risk Engine — Component 8

Multi-signal abuse risk scorer (0–100).

Replaces the single-signal hourly spike counter in UsageTracker.

Signals (weighted):
    ip_reputation       High  — threat intelligence score
    token_velocity      High  — tokens/hour rate
    request_entropy     High  — variance of prompts (low = bot)
    payment_failure_rate Medium — failed payments ratio
    account_age_days    Medium — newer accounts = higher risk
    geo_switching       Medium — distinct geo locations in 24h
    prompt_similarity   Low   — cosine sim of last N prompts (spam)
    device_consistency  Low   — device fingerprint stability

Actions by score:
    0–40:  allow
    40–60: throttle (50% capacity)
    60–80: captcha + shadow_ban
    80–95: require_recharge + disable_streaming
    95+:   disable_account
"""
from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

# ── Thresholds (override via env) ─────────────────────────────────────────
THRESH_THROTTLE         = int(os.getenv("RISK_THRESH_THROTTLE", "40"))
THRESH_CAPTCHA          = int(os.getenv("RISK_THRESH_CAPTCHA", "60"))
THRESH_DISABLE_STREAM   = int(os.getenv("RISK_THRESH_DISABLE_STREAM", "80"))
THRESH_DISABLE_ACCOUNT  = int(os.getenv("RISK_THRESH_DISABLE", "95"))

ACTION_ALLOW            = "allow"
ACTION_THROTTLE         = "throttle"
ACTION_CAPTCHA          = "captcha"
ACTION_SHADOW_BAN       = "shadow_ban"
ACTION_DISABLE_STREAM   = "disable_streaming"
ACTION_DISABLE          = "disable_account"


@dataclass
class RiskContext:
    """Input signals for risk assessment."""
    user_id: str
    request_id: Optional[str] = None
    ip_address: Optional[str] = None
    device_hash: Optional[str] = None

    # Velocity signals (populated from Redis counters)
    token_velocity: int = 0          # tokens generated in last hour
    hourly_requests: int = 0         # requests in last hour
    geo_switching_count: int = 0     # distinct geo locations in 24h

    # Account signals
    account_age_days: int = 999      # how old the account is
    payment_failure_rate: float = 0.0  # failed / total payment attempts

    # Behavioural signals
    request_entropy: float = 1.0     # 0=all identical prompts, 1=fully diverse
    prompt_similarity: float = 0.0   # avg cosine sim of last 10 prompts (high=spam)
    ip_reputation_score: float = 0.0 # 0=clean, 1=known threat (from threat intel)

    # Optional: already-computed abuse flag from UsageTracker
    is_spike: bool = False


@dataclass
class RiskResult:
    risk_score: int                  # 0–100
    action: str                      # allow | throttle | captcha | shadow_ban | disable_streaming | disable_account
    risk_factors: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)


class RiskEngine:
    """
    Deterministic multi-signal risk scorer.
    Same inputs always produce the same score (no randomness).
    """

    def assess(self, ctx: RiskContext) -> RiskResult:
        """Compute risk score and determine action."""
        score = 0
        factors: list[str] = []

        # ── Signal 1: IP reputation (0–25 pts) ───────────────────
        if ctx.ip_reputation_score >= 0.8:
            score += 25
            factors.append("ip_known_threat")
        elif ctx.ip_reputation_score >= 0.5:
            score += 12
            factors.append("ip_suspicious")

        # ── Signal 2: Token velocity (0–20 pts) ──────────────────
        token_limit = int(os.getenv("RISK_TOKEN_VELOCITY_LIMIT", "50000"))
        if ctx.token_velocity > token_limit * 3:
            score += 20
            factors.append(f"token_velocity_critical:{ctx.token_velocity}")
        elif ctx.token_velocity > token_limit:
            score += 10
            factors.append(f"token_velocity_high:{ctx.token_velocity}")

        # ── Signal 3: Request spike (0–20 pts) ───────────────────
        spike_limit = int(os.getenv("ABUSE_SPIKE_THRESHOLD", "50"))
        if ctx.hourly_requests > spike_limit * 4:
            score += 20
            factors.append(f"request_spike_critical:{ctx.hourly_requests}")
        elif ctx.hourly_requests > spike_limit * 2:
            score += 10
            factors.append(f"request_spike_high:{ctx.hourly_requests}")
        elif ctx.is_spike:
            score += 5
            factors.append("request_spike")

        # ── Signal 4: Request entropy / bot pattern (0–15 pts) ───
        if ctx.request_entropy < 0.10:
            score += 15
            factors.append("bot_pattern_entropy_critical")
        elif ctx.request_entropy < 0.25:
            score += 8
            factors.append("bot_pattern_entropy_low")

        # ── Signal 5: Prompt similarity spam (0–10 pts) ──────────
        if ctx.prompt_similarity >= 0.97:
            score += 10
            factors.append("prompt_spam_identical")
        elif ctx.prompt_similarity >= 0.90:
            score += 5
            factors.append("prompt_spam_high_similarity")

        # ── Signal 6: Payment failure rate (0–10 pts) ────────────
        if ctx.payment_failure_rate >= 0.8:
            score += 10
            factors.append(f"payment_failure_high:{ctx.payment_failure_rate:.0%}")
        elif ctx.payment_failure_rate >= 0.5:
            score += 5
            factors.append("payment_failure_moderate")

        # ── Signal 7: Account age (0–10 pts) ─────────────────────
        if ctx.account_age_days < 1:
            score += 10
            factors.append("account_brand_new")
        elif ctx.account_age_days < 3:
            score += 5
            factors.append("account_very_new")

        # ── Signal 8: Geo switching (0–10 pts) ───────────────────
        if ctx.geo_switching_count >= 5:
            score += 10
            factors.append(f"geo_switching_high:{ctx.geo_switching_count}")
        elif ctx.geo_switching_count >= 3:
            score += 4
            factors.append("geo_switching_moderate")

        # Clamp to 0–100
        score = min(100, max(0, score))
        action = self._score_to_action(score)

        return RiskResult(
            risk_score=score,
            action=action,
            risk_factors=factors,
            details={
                "token_velocity": ctx.token_velocity,
                "hourly_requests": ctx.hourly_requests,
                "account_age_days": ctx.account_age_days,
                "ip_reputation": ctx.ip_reputation_score,
                "request_entropy": ctx.request_entropy,
            },
        )

    async def assess_and_persist(
        self,
        ctx: RiskContext,
        db,                          # AsyncSession — optional, pass None to skip DB write
    ) -> RiskResult:
        """Assess and write audit row to risk_assessments table."""
        result = self.assess(ctx)

        if db is not None:
            try:
                from database.models import RiskAssessment
                row = RiskAssessment(
                    user_id=ctx.user_id,
                    request_id=ctx.request_id,
                    risk_score=result.risk_score,
                    risk_factors=result.risk_factors,
                    action_taken=result.action,
                    ip_address=ctx.ip_address,
                    device_hash=ctx.device_hash,
                    token_velocity=ctx.token_velocity,
                    hourly_requests=ctx.hourly_requests,
                    geo_switching_count=ctx.geo_switching_count,
                    payment_failure_rate=ctx.payment_failure_rate,
                    account_age_days=ctx.account_age_days,
                )
                db.add(row)
                await db.flush()
            except Exception as exc:
                logger.warning("RiskEngine: failed to persist assessment: %s", exc)

        if result.risk_score >= THRESH_CAPTCHA:
            logger.warning(
                "RiskEngine: HIGH RISK user=%s score=%d action=%s factors=%s",
                ctx.user_id, result.risk_score, result.action, result.risk_factors,
            )

        return result

    @staticmethod
    def _score_to_action(score: int) -> str:
        if score >= THRESH_DISABLE_ACCOUNT:
            return ACTION_DISABLE
        if score >= THRESH_DISABLE_STREAM:
            return ACTION_DISABLE_STREAM
        if score >= THRESH_CAPTCHA:
            return ACTION_SHADOW_BAN
        if score >= THRESH_THROTTLE:
            return ACTION_THROTTLE
        return ACTION_ALLOW

    @staticmethod
    def device_hash(user_agent: str, accept_language: str, platform: str) -> str:
        """Produce a stable device fingerprint from request headers."""
        raw = f"{user_agent}|{accept_language}|{platform}"
        return hashlib.sha256(raw.encode()).hexdigest()[:32]


_engine: Optional[RiskEngine] = None

def get_risk_engine() -> RiskEngine:
    global _engine
    if _engine is None:
        _engine = RiskEngine()
    return _engine
