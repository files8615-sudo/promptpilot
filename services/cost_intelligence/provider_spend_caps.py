"""
Provider Spend Caps -- Phase 2

Per-provider daily spend tracking with freeze-on-breach logic.

Redis schema:
    cost:provider:{name}:day:{YYYY-MM-DD}   INCR (micro-USD)  TTL=25h
    cp:provider:{name}:frozen               1                  TTL=86400

Env vars:
    PROVIDER_CAP_OPENAI      (default 5000 USD/day)
    PROVIDER_CAP_ANTHROPIC   (default 3000 USD/day)
    PROVIDER_CAP_GROQ        (default 1000 USD/day)
    PROVIDER_CAP_GEMINI      (default 2000 USD/day)
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

# ── Default caps per provider (USD) ────────────────────────────────────────
_DEFAULT_CAPS: dict[str, float] = {
    "openai":    float(os.getenv("PROVIDER_CAP_OPENAI",    "5000")),
    "anthropic": float(os.getenv("PROVIDER_CAP_ANTHROPIC", "3000")),
    "groq":      float(os.getenv("PROVIDER_CAP_GROQ",      "1000")),
    "gemini":    float(os.getenv("PROVIDER_CAP_GEMINI",    "2000")),
}

_MICRO = 1_000_000
_DAY_TTL = 25 * 3600       # 25h so key spans UTC midnight
_FREEZE_TTL = 86_400       # 24h freeze


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _get_redis():
    """Get Redis via wrapper; returns None when unavailable."""
    try:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        return wrapper.get_raw_client() if wrapper.health.is_available else None
    except Exception:
        return None


def _get_cap(provider: str) -> float:
    """Look up the daily cap for a provider, falling back to env var then default."""
    key = f"PROVIDER_CAP_{provider.upper()}"
    if provider.lower() in _DEFAULT_CAPS:
        # Already loaded from env at import time
        return _DEFAULT_CAPS[provider.lower()]
    # Unknown provider – check env or return a safe default
    return float(os.getenv(key, "500"))


# ── Prometheus counter (optional – gracefully skipped if not available) ────
def _inc_breach_counter(provider: str) -> None:
    try:
        from prometheus_client import Counter  # type: ignore
        c = Counter(
            "provider_cap_breach_total",
            "Number of times a provider daily cap was breached",
            ["provider"],
        )
        c.labels(provider=provider).inc()
    except Exception:
        pass


class ProviderSpendCaps:
    """Track and enforce per-provider daily spend caps."""

    # ── Public async interface ─────────────────────────────────────────────

    async def check_provider(self, provider: str) -> dict:
        """
        Return spend status for a provider.

        Returns:
            {
                provider: str,
                allowed: bool,
                spent_usd: float,
                cap_usd: float,
                pct_used: float,
                state: "normal" | "warning" | "frozen",
            }
        """
        provider = provider.lower()
        cap_usd = _get_cap(provider)

        frozen = await self.is_provider_frozen(provider)
        if frozen:
            spent_usd = await self._get_spent(provider)
            return {
                "provider": provider,
                "allowed": False,
                "spent_usd": round(spent_usd, 6),
                "cap_usd": cap_usd,
                "pct_used": round(spent_usd / max(cap_usd, 0.001) * 100, 2),
                "state": "frozen",
            }

        spent_usd = await self._get_spent(provider)
        pct = spent_usd / max(cap_usd, 0.001)

        if pct >= 1.0:
            await self.freeze_provider(provider, spent_usd)
            return {
                "provider": provider,
                "allowed": False,
                "spent_usd": round(spent_usd, 6),
                "cap_usd": cap_usd,
                "pct_used": round(pct * 100, 2),
                "state": "frozen",
            }

        state = "warning" if pct >= 0.80 else "normal"
        return {
            "provider": provider,
            "allowed": True,
            "spent_usd": round(spent_usd, 6),
            "cap_usd": cap_usd,
            "pct_used": round(pct * 100, 2),
            "state": state,
        }

    async def record_provider_cost(self, provider: str, cost_usd: float) -> None:
        """Atomically record spend for a provider (micro-USD INCR)."""
        if cost_usd <= 0:
            return
        provider = provider.lower()
        r = _get_redis()
        if not r:
            return

        micro = int(cost_usd * _MICRO)
        key = f"cost:provider:{provider}:day:{_today()}"
        try:
            pipe = r.pipeline()
            pipe.incrby(key, micro)
            pipe.expire(key, _DAY_TTL)
            await asyncio.wait_for(pipe.execute(), timeout=0.3)
        except Exception as exc:
            logger.warning("ProviderSpendCaps record failed: %s", exc)

    async def freeze_provider(self, provider: str, spent_usd: float) -> None:
        """Mark a provider as frozen and emit observability signals."""
        provider = provider.lower()
        logger.warning(
            "PROVIDER_CAP_BREACHED provider=%s spent_usd=%.4f",
            provider,
            spent_usd,
        )
        _inc_breach_counter(provider)

        r = _get_redis()
        if not r:
            return
        freeze_key = f"cp:provider:{provider}:frozen"
        try:
            await asyncio.wait_for(
                r.set(freeze_key, "1", ex=_FREEZE_TTL),
                timeout=0.3,
            )
        except Exception as exc:
            logger.warning("ProviderSpendCaps freeze_provider failed: %s", exc)

    async def is_provider_frozen(self, provider: str) -> bool:
        """Return True if this provider is currently frozen."""
        provider = provider.lower()
        r = _get_redis()
        if not r:
            return False
        freeze_key = f"cp:provider:{provider}:frozen"
        try:
            val = await asyncio.wait_for(r.get(freeze_key), timeout=0.3)
            return bool(val)
        except Exception as exc:
            logger.debug("is_provider_frozen check failed: %s", exc)
            return False

    async def get_all_provider_status(self) -> dict:
        """Return spend status for all known providers."""
        providers = list(_DEFAULT_CAPS.keys())
        # Also pick up any PROVIDER_CAP_XXX env vars for unknown providers
        for key in os.environ:
            if key.startswith("PROVIDER_CAP_"):
                name = key[len("PROVIDER_CAP_"):].lower()
                if name not in providers:
                    providers.append(name)

        result = {}
        for provider in providers:
            try:
                result[provider] = await self.check_provider(provider)
            except Exception as exc:
                result[provider] = {"error": str(exc)}
        return {"providers": result}

    # ── Internal helpers ───────────────────────────────────────────────────

    async def _get_spent(self, provider: str) -> float:
        r = _get_redis()
        if not r:
            return 0.0
        key = f"cost:provider:{provider}:day:{_today()}"
        try:
            raw = await asyncio.wait_for(r.get(key), timeout=0.3)
            return int(raw or 0) / _MICRO
        except Exception:
            return 0.0


# ── Singleton ──────────────────────────────────────────────────────────────
_caps_instance: Optional[ProviderSpendCaps] = None


def get_provider_spend_caps() -> ProviderSpendCaps:
    global _caps_instance
    if _caps_instance is None:
        _caps_instance = ProviderSpendCaps()
    return _caps_instance
