"""
telemetry/tenant_sampler.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━
Per-tenant dynamic sampling rate manager.

Loads sampling rates from Redis at startup and maintains a background
refresh loop. Allows SRE to adjust per-tenant sampling rates at runtime
(e.g., ramp a specific tenant to 100% during an incident) without restarts.

Redis key format: ``otel:sample_rate:{tenant_id}``  → float (0.0 – 1.0)
Redis key format: ``otel:sample_rate:__global__``   → float (global fallback)
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Dict, Optional

logger = logging.getLogger(__name__)

_REFRESH_INTERVAL_SEC = float(os.getenv("TENANT_SAMPLER_REFRESH_SEC", "30"))
_REDIS_PREFIX = "otel:sample_rate:"


class TenantSampler:
    """
    Dynamically loads and refreshes per-tenant OTel sampling rates from Redis.

    Usage::

        sampler = TenantSampler(redis_client)
        await sampler.load()
        asyncio.create_task(sampler.refresh_loop())
    """

    def __init__(self, redis_client=None):
        self._redis = redis_client
        self._rates: Dict[str, float] = {}
        self._running = False

    async def load(self) -> None:
        """Load all tenant sampling rates from Redis."""
        if self._redis is None:
            logger.info("TenantSampler: No Redis client — using global defaults only")
            return
        try:
            # Scan for all otel:sample_rate:* keys
            keys = await self._redis.keys(f"{_REDIS_PREFIX}*")
            for key in keys:
                val = await self._redis.get(key)
                if val is not None:
                    tenant_id = key.replace(_REDIS_PREFIX, "")
                    try:
                        rate = float(val)
                        self._rates[tenant_id] = max(0.0, min(1.0, rate))
                    except (ValueError, TypeError):
                        logger.warning(f"TenantSampler: Invalid rate for {key}: {val!r}")

            # Push rates into the adaptive sampler
            try:
                from telemetry.adaptive_sampler import set_tenant_sample_rate
                for tenant_id, rate in self._rates.items():
                    if tenant_id != "__global__":
                        set_tenant_sample_rate(tenant_id, rate)
                logger.info(
                    f"TenantSampler: Loaded {len(self._rates)} tenant rates from Redis"
                )
            except ImportError:
                pass

        except Exception as exc:
            logger.error(f"TenantSampler.load() failed: {exc}")

    async def set_rate(self, tenant_id: str, rate: float) -> None:
        """
        Set a per-tenant sampling rate and persist to Redis.
        Takes effect immediately in the current process.
        Other processes will pick it up within REFRESH_INTERVAL_SEC.
        """
        rate = max(0.0, min(1.0, rate))
        self._rates[tenant_id] = rate
        try:
            from telemetry.adaptive_sampler import set_tenant_sample_rate
            set_tenant_sample_rate(tenant_id, rate)
        except ImportError:
            pass

        if self._redis is not None:
            try:
                await self._redis.set(f"{_REDIS_PREFIX}{tenant_id}", str(rate))
                logger.info(f"TenantSampler: Set {tenant_id} sample_rate={rate:.3f}")
            except Exception as exc:
                logger.error(f"TenantSampler.set_rate Redis write failed: {exc}")

    async def get_rate(self, tenant_id: str) -> Optional[float]:
        """Get the current sampling rate for a tenant."""
        return self._rates.get(tenant_id)

    async def refresh_loop(self) -> None:
        """
        Background refresh loop. Reload rates from Redis every REFRESH_INTERVAL_SEC.
        Cancel the task on shutdown.
        """
        self._running = True
        logger.info(f"TenantSampler: refresh loop started (every {_REFRESH_INTERVAL_SEC}s)")
        while self._running:
            await asyncio.sleep(_REFRESH_INTERVAL_SEC)
            await self.load()

    def stop(self) -> None:
        self._running = False

    def snapshot(self) -> Dict[str, float]:
        """Return a copy of the current rates dictionary for monitoring."""
        return dict(self._rates)
