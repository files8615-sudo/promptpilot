"""
services.control_plane.watchdog
===============================
ControlPlane Watchdog Process.

Monitors the control plane heartbeat and canaries the health endpoint.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Dict, Any, Optional

import httpx
from .heartbeat import async_get_heartbeat_age_seconds

logger = logging.getLogger(__name__)

_WATCHDOG_INTERVAL_SECONDS = 45
_CANARY_INTERVAL_SECONDS = 60
_HEARTBEAT_MAX_AGE = 90


class ControlPlaneWatchdog:
    """
    Monitors the heartbeat from the control plane and periodically canaries
    a health endpoint to ensure the control plane is actually responsive.
    """

    def __init__(self, redis_client=None) -> None:
        self._redis = redis_client
        self._running: bool = False
        self._canary_url = os.getenv("CP_CANARY_URL", "http://localhost:8000/health")
        self._last_canary_time = 0.0
        self._last_canary_ok: bool = True
        self._consecutive_failures: int = 0
        self._http = httpx.AsyncClient(timeout=5.0)
        self._heartbeat_age: Optional[float] = None
        self._heartbeat_ok: bool = True

    async def start(self) -> None:
        self._running = True
        logger.info("ControlPlaneWatchdog starting (interval=%ss)", _WATCHDOG_INTERVAL_SECONDS)

        while self._running:
            await self._check_heartbeat()
            await self._check_canary()
            await asyncio.sleep(_WATCHDOG_INTERVAL_SECONDS)

    async def stop(self) -> None:
        self._running = False
        await self._http.aclose()
        logger.info("ControlPlaneWatchdog stop requested")

    async def _check_heartbeat(self) -> None:
        if not self._redis:
            return

        # First verify Redis connectivity to distinguish between:
        #   (a) Redis is offline  → infrastructure issue, log WARNING
        #   (b) Redis is up but key missing/stale → genuine heartbeat failure, log CRITICAL
        try:
            await self._redis.ping()
            redis_reachable = True
        except Exception as _ping_exc:
            logger.warning(
                "CONTROL_PLANE_HEARTBEAT: Redis unreachable (%s) — "
                "heartbeat check skipped until Redis recovers",
                _ping_exc,
            )
            self._heartbeat_ok = False
            return

        age = await async_get_heartbeat_age_seconds(self._redis)
        self._heartbeat_age = age

        if age is None:
            self._heartbeat_ok = False
            logger.critical("CONTROL_PLANE_HEARTBEAT_MISSING: No heartbeat found in Redis")
        elif age > _HEARTBEAT_MAX_AGE:
            self._heartbeat_ok = False
            logger.critical("CONTROL_PLANE_HEARTBEAT_MISSING: Heartbeat stale (age=%.1fs)", age)
        else:
            self._heartbeat_ok = True

    async def _check_canary(self) -> None:
        import time
        now = time.time()
        if now - self._last_canary_time < _CANARY_INTERVAL_SECONDS:
            return
            
        self._last_canary_time = now
        
        try:
            resp = await self._http.get(self._canary_url)
            if resp.status_code in (200, 206):
                self._last_canary_ok = True
                self._consecutive_failures = 0
            else:
                self._last_canary_ok = False
                self._consecutive_failures += 1
        except Exception as e:
            logger.warning("Canary check failed: %s", e)
            self._last_canary_ok = False
            self._consecutive_failures += 1

        if self._consecutive_failures >= 3:
            logger.critical("CONTROL_PLANE_CANARY_FAILED: 3 consecutive failures to %s", self._canary_url)

    def get_watchdog_status(self) -> Dict[str, Any]:
        return {
            "heartbeat_ok": self._heartbeat_ok,
            "heartbeat_age_seconds": self._heartbeat_age,
            "last_canary_ok": self._last_canary_ok,
            "consecutive_failures": self._consecutive_failures,
        }
