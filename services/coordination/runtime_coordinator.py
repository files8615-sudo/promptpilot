"""
services/coordination/runtime_coordinator.py
────────────────────────────────────────────
Global Runtime Coordinator — Single Source of Truth for Orchestration State.

Responsibilities:
  • Route freezing     — temporarily exclude a degraded provider from the pool
  • Provider pressure  — flag that a provider is under high concurrency / latency pressure
  • Emergency overrides — force a specific routing policy globally (e.g. cost_priority)
  • Traffic shaping config — expose QoS parameters consumed by TrafficShapingLayer
  • Degradation mode   — coordinated system-wide degradation announcements

All state is stored in Redis (with an in-memory fallback for tests / Redis-offline).
All mutations propagate atomically via Redis SET/SETEX so that every runtime
instance sees consistent state without a separate pub/sub channel.

Usage::
    coordinator = get_runtime_coordinator()
    await coordinator.freeze_route("openai", duration_seconds=120)
    if await coordinator.is_route_frozen("openai"):
        ...
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Dict, Optional, Set

logger = logging.getLogger(__name__)

# ── Redis key prefixes ────────────────────────────────────────────────────────

_PFX_FROZEN     = "coordinator:frozen:"          # SETEX <provider> duration
_PFX_PRESSURE   = "coordinator:pressure:"        # SET   <provider> 1/0
_KEY_OVERRIDE   = "coordinator:emergency_override"  # SET policy_name
_KEY_DEGRADE    = "coordinator:degradation_mode"    # SET normal|under_pressure|emergency
_KEY_QOS_CEIL   = "coordinator:qos_concurrency_pct" # SET float 0.0-1.0

# Defaults
_DEFAULT_FREEZE_SECS   = 120
_DEFAULT_PRESSURE_SECS = 180
_PRESSURE_TTL          = 300   # auto-clear pressure flag after 5m if not renewed


class RuntimeCoordinatorService:
    """
    Thread-safe, Redis-backed global runtime coordinator.

    Fallback to in-process memory when Redis is unavailable so the hot
    execution path is never blocked.
    """

    def __init__(self, redis_client=None) -> None:
        self._redis = redis_client
        self._lock  = threading.Lock()

        # ── In-memory fallback state ──────────────────────────────────────
        self._frozen_local:   Dict[str, float] = {}   # provider → expires_at
        self._pressure_local: Dict[str, float] = {}   # provider → expires_at
        self._override_local: Optional[str]    = None
        self._degrade_local:  str              = "normal"

    # ── Redis helpers ─────────────────────────────────────────────────────────

    def _get_client(self):
        if self._redis:
            return self._redis
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            if wrapper and wrapper.health.is_available:
                return wrapper.get_raw_client()
        except Exception:
            pass
        return None

    # ── Route freezing ────────────────────────────────────────────────────────

    async def freeze_route(
        self,
        provider: str,
        duration_seconds: int = _DEFAULT_FREEZE_SECS,
        reason: str = "coordinator",
    ) -> None:
        """
        Temporarily exclude *provider* from routing for *duration_seconds*.
        Thread-safe; propagates to all instances via Redis.
        """
        p = provider.lower().strip()
        logger.warning(
            "coordinator.route_freeze provider=%s duration=%ds reason=%s",
            p, duration_seconds, reason,
        )
        r = self._get_client()
        if r:
            try:
                await r.setex(f"{_PFX_FROZEN}{p}", duration_seconds, "1")
                return
            except Exception as exc:
                logger.debug("coordinator.freeze_route redis error: %s", exc)

        # In-memory fallback
        with self._lock:
            self._frozen_local[p] = time.monotonic() + duration_seconds

    async def unfreeze_route(self, provider: str) -> None:
        """Immediately remove a route freeze for *provider*."""
        p = provider.lower().strip()
        r = self._get_client()
        if r:
            try:
                await r.delete(f"{_PFX_FROZEN}{p}")
            except Exception:
                pass
        with self._lock:
            self._frozen_local.pop(p, None)
        logger.info("coordinator.route_unfreeze provider=%s", p)

    async def unfreeze_all(self) -> None:
        """Clear all active route freezes."""
        r = self._get_client()
        if r:
            try:
                keys = await r.keys(f"{_PFX_FROZEN}*")
                if keys:
                    await r.delete(*keys)
            except Exception:
                pass
        with self._lock:
            self._frozen_local.clear()
        logger.info("coordinator.unfreeze_all")

    async def is_route_frozen(self, provider: str) -> bool:
        """Return True if *provider* is currently frozen."""
        p = provider.lower().strip()
        r = self._get_client()
        if r:
            try:
                val = await r.get(f"{_PFX_FROZEN}{p}")
                return bool(val)
            except Exception:
                pass

        # In-memory fallback
        with self._lock:
            expires = self._frozen_local.get(p, 0.0)
            if expires > time.monotonic():
                return True
            self._frozen_local.pop(p, None)
            return False

    def is_route_frozen_sync(self, provider: str) -> bool:
        """Synchronous check (in-memory only) for hot-path use without await."""
        p = provider.lower().strip()
        with self._lock:
            expires = self._frozen_local.get(p, 0.0)
            if expires > time.monotonic():
                return True
            self._frozen_local.pop(p, None)
            return False

    # ── Provider pressure ─────────────────────────────────────────────────────

    async def set_provider_pressure(
        self,
        provider: str,
        under_pressure: bool,
        ttl_seconds: int = _PRESSURE_TTL,
    ) -> None:
        """Mark *provider* as under concurrency / latency pressure."""
        p = provider.lower().strip()
        r = self._get_client()
        if r:
            try:
                if under_pressure:
                    await r.setex(f"{_PFX_PRESSURE}{p}", ttl_seconds, "1")
                else:
                    await r.delete(f"{_PFX_PRESSURE}{p}")
                return
            except Exception as exc:
                logger.debug("coordinator.set_pressure redis error: %s", exc)

        with self._lock:
            if under_pressure:
                self._pressure_local[p] = time.monotonic() + ttl_seconds
            else:
                self._pressure_local.pop(p, None)

    async def is_provider_under_pressure(self, provider: str) -> bool:
        """Return True if *provider* is currently flagged as under pressure."""
        p = provider.lower().strip()
        r = self._get_client()
        if r:
            try:
                val = await r.get(f"{_PFX_PRESSURE}{p}")
                return bool(val)
            except Exception:
                pass

        with self._lock:
            expires = self._pressure_local.get(p, 0.0)
            if expires > time.monotonic():
                return True
            self._pressure_local.pop(p, None)
            return False

    def is_provider_under_pressure_sync(self, provider: str) -> bool:
        """Synchronous in-memory check."""
        p = provider.lower().strip()
        with self._lock:
            expires = self._pressure_local.get(p, 0.0)
            if expires > time.monotonic():
                return True
            self._pressure_local.pop(p, None)
            return False

    # ── Emergency policy override ─────────────────────────────────────────────

    async def set_emergency_override(self, policy: str) -> None:
        """
        Force a specific routing policy globally.
        e.g. 'cost_priority' during a margin collapse event.
        """
        logger.warning("coordinator.emergency_override policy=%s", policy)
        r = self._get_client()
        if r:
            try:
                await r.set(_KEY_OVERRIDE, policy)
                return
            except Exception:
                pass
        with self._lock:
            self._override_local = policy

    async def clear_emergency_override(self) -> None:
        """Clear any active emergency policy override."""
        r = self._get_client()
        if r:
            try:
                await r.delete(_KEY_OVERRIDE)
            except Exception:
                pass
        with self._lock:
            self._override_local = None
        logger.info("coordinator.emergency_override cleared")

    async def get_emergency_override(self) -> Optional[str]:
        """Return the current emergency override policy name, or None."""
        r = self._get_client()
        if r:
            try:
                val = await r.get(_KEY_OVERRIDE)
                if val:
                    return val.decode() if isinstance(val, bytes) else val
            except Exception:
                pass
        with self._lock:
            return self._override_local

    def get_emergency_override_sync(self) -> Optional[str]:
        """Synchronous in-memory check for use in the decide() hot path."""
        with self._lock:
            return self._override_local

    # ── System degradation mode ───────────────────────────────────────────────

    async def set_degradation_mode(self, mode: str) -> None:
        """
        Set the global system degradation mode.
        Values: 'normal' | 'under_pressure' | 'emergency'
        """
        logger.warning("coordinator.degradation_mode mode=%s", mode)
        r = self._get_client()
        if r:
            try:
                await r.set(_KEY_DEGRADE, mode)
                return
            except Exception:
                pass
        with self._lock:
            self._degrade_local = mode

    async def get_degradation_mode(self) -> str:
        """Return the current system degradation mode."""
        r = self._get_client()
        if r:
            try:
                val = await r.get(_KEY_DEGRADE)
                if val:
                    return val.decode() if isinstance(val, bytes) else val
            except Exception:
                pass
        with self._lock:
            return self._degrade_local

    # ── Snapshot (observability) ──────────────────────────────────────────────

    async def get_snapshot(self) -> dict:
        """
        Return a full, serialisable snapshot of coordinator state.
        Used by the admin API and dashboards.
        """
        r = self._get_client()
        frozen_providers: list[str] = []
        pressure_providers: list[str] = []
        override: Optional[str] = None
        degrade_mode = "normal"

        if r:
            try:
                frozen_keys   = await r.keys(f"{_PFX_FROZEN}*")
                pressure_keys = await r.keys(f"{_PFX_PRESSURE}*")
                frozen_providers   = [k.decode().replace(_PFX_FROZEN, "")   for k in frozen_keys]
                pressure_providers = [k.decode().replace(_PFX_PRESSURE, "") for k in pressure_keys]
                raw_ov = await r.get(_KEY_OVERRIDE)
                raw_dm = await r.get(_KEY_DEGRADE)
                if raw_ov:
                    override = raw_ov.decode() if isinstance(raw_ov, bytes) else raw_ov
                if raw_dm:
                    degrade_mode = raw_dm.decode() if isinstance(raw_dm, bytes) else raw_dm
            except Exception:
                pass
        else:
            with self._lock:
                now = time.monotonic()
                frozen_providers   = [p for p, exp in self._frozen_local.items()   if exp > now]
                pressure_providers = [p for p, exp in self._pressure_local.items() if exp > now]
                override      = self._override_local
                degrade_mode  = self._degrade_local

        return {
            "frozen_providers":   frozen_providers,
            "pressure_providers": pressure_providers,
            "emergency_override": override,
            "degradation_mode":   degrade_mode,
        }


# ── Singleton ─────────────────────────────────────────────────────────────────

_coordinator: Optional[RuntimeCoordinatorService] = None
_coordinator_lock = threading.Lock()


def get_runtime_coordinator() -> RuntimeCoordinatorService:
    global _coordinator
    if _coordinator is None:
        with _coordinator_lock:
            if _coordinator is None:
                _coordinator = RuntimeCoordinatorService()
    return _coordinator
