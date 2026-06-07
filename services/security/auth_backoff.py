"""
auth_backoff.py
━━━━━━━━━━━━━━━
Dynamic exponential lockout brute-force protection manager.
Enforces computationally hard delays and lockouts for critical authentication routes.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional, Dict
from fastapi import Request, HTTPException

logger = logging.getLogger(__name__)

# Lockout registry for local fallback when Redis is offline
import sys
if not hasattr(sys, "_local_auth_failure_registry"):
    sys._local_auth_failure_registry = {}
_local_failure_registry: Dict[str, dict] = sys._local_auth_failure_registry


class AuthBackoffService:
    """Manages authentication brute-force backoff states using Redis or local storage fallback."""

    def __init__(self, key_prefix: str = "auth_backoff", window_seconds: int = 900):
        self.key_prefix = key_prefix
        self.window_seconds = window_seconds  # 15 minutes failure history window

    def _get_redis(self):
        try:
            from shared_state import get_cache_redis_client
            return get_cache_redis_client()
        except Exception:
            return None

    def _calculate_delay(self, failures: int) -> float:
        """Calculates backoff delay: min(30.0, 1.5 ** failures)."""
        if failures <= 0:
            return 0.0
        return min(30.0, 1.5 ** failures)

    async def check_backoff(self, request: Request, identifier: Optional[str] = None) -> None:
        """
        Checks if active brute-force backoff exists for client IP or custom identifier.
        Raises 429 Too Many Requests if the lockout delay window has not expired.
        """
        client_ip = request.headers.get("x-forwarded-for") or (request.client.host if request.client else "unknown")
        
        # Check both IP and dynamic identifier (e.g. username / user_id)
        targets = [f"ip:{client_ip}"]
        if identifier:
            targets.append(f"id:{identifier}")

        now = time.time()
        redis = self._get_redis()

        for target in targets:
            key = f"{self.key_prefix}:{target}"
            failures = 0
            last_fail = 0.0

            if redis:
                try:
                    pipeline = redis.pipeline()
                    pipeline.get(f"{key}:failures")
                    pipeline.get(f"{key}:last_fail")
                    res = await asyncio.wait_for(pipeline.execute(), timeout=1.0)
                    failures = int(res[0]) if res[0] else 0
                    last_fail = float(res[1]) if res[1] else 0.0
                except Exception as e:
                    logger.warning("auth_backoff: Redis fetch failed, using local: %s", e)
                    redis = None  # Force local fallback

            if not redis:
                # Local fallback
                print(f"[DEBUG check_backoff] key={key} registry_keys={list(_local_failure_registry.keys())}")
                record = _local_failure_registry.get(key, {"failures": 0, "last_fail": 0.0})
                failures = record["failures"]
                last_fail = record["last_fail"]
                print(f"[DEBUG check_backoff] failures={failures} last_fail={last_fail}")

            if failures > 0:
                delay = self._calculate_delay(failures)
                elapsed = now - last_fail
                if elapsed < delay:
                    import math
                    remaining = int(math.ceil(delay - elapsed))
                    logger.warning(
                        "Brute-force protection: Blocked auth attempt from target '%s'. Lockout active. Remaining: %ds",
                        target, remaining
                    )
                    raise HTTPException(
                        status_code=429,
                        detail={
                            "error": "brute_force_lockout",
                            "message": f"Too many failed login attempts. Lockout active. Please try again in {remaining} seconds.",
                            "retry_after": remaining
                        },
                        headers={"Retry-After": str(remaining)}
                    )

    async def record_failure(self, request: Request, identifier: Optional[str] = None) -> None:
        """Increments failure counts for both client IP and custom identifier."""
        client_ip = request.headers.get("x-forwarded-for") or (request.client.host if request.client else "unknown")
        
        targets = [f"ip:{client_ip}"]
        if identifier:
            targets.append(f"id:{identifier}")

        now = time.time()
        redis = self._get_redis()

        for target in targets:
            key = f"{self.key_prefix}:{target}"
            
            if redis:
                try:
                    pipeline = redis.pipeline()
                    pipeline.incr(f"{key}:failures")
                    pipeline.set(f"{key}:last_fail", str(now))
                    pipeline.expire(f"{key}:failures", self.window_seconds)
                    pipeline.expire(f"{key}:last_fail", self.window_seconds)
                    await asyncio.wait_for(pipeline.execute(), timeout=1.0)
                    logger.debug("auth_backoff: Recorded failure on Redis for %s", target)
                    continue
                except Exception as e:
                    logger.warning("auth_backoff: Redis increment failed, using local: %s", e)
                    redis = None

            if not redis:
                print(f"[DEBUG record_failure] key={key} registry_keys={list(_local_failure_registry.keys())}")
                record = _local_failure_registry.get(key, {"failures": 0, "last_fail": 0.0})
                record["failures"] += 1
                record["last_fail"] = now
                _local_failure_registry[key] = record
                print(f"[DEBUG record_failure] success writing back failures={record['failures']} keys={list(_local_failure_registry.keys())}")
                logger.debug("auth_backoff: Recorded local failure for %s (count: %d)", target, record["failures"])

    async def record_success(self, request: Request, identifier: Optional[str] = None) -> None:
        """Clears failure counts for client IP and custom identifier on successful authentication."""
        client_ip = request.headers.get("x-forwarded-for") or (request.client.host if request.client else "unknown")
        
        targets = [f"ip:{client_ip}"]
        if identifier:
            targets.append(f"id:{identifier}")

        redis = self._get_redis()

        for target in targets:
            key = f"{self.key_prefix}:{target}"
            
            if redis:
                try:
                    pipeline = redis.pipeline()
                    pipeline.delete(f"{key}:failures")
                    pipeline.delete(f"{key}:last_fail")
                    await asyncio.wait_for(pipeline.execute(), timeout=1.0)
                    logger.debug("auth_backoff: Cleared success state on Redis for %s", target)
                    continue
                except Exception as e:
                    logger.warning("auth_backoff: Redis delete failed: %s", e)
                    redis = None

            if not redis:
                _local_failure_registry.pop(key, None)
                logger.debug("auth_backoff: Cleared success state locally for %s", target)


# Global singleton instance
_global_auth_backoff = AuthBackoffService()

def get_auth_backoff_service() -> AuthBackoffService:
    return _global_auth_backoff
