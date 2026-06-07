from __future__ import annotations

import asyncio
import logging
import os

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

logger = logging.getLogger(__name__)


class BulkheadMiddleware(BaseHTTPMiddleware):
    """Split high-risk request paths into separate concurrency lanes."""

    PAYMENT_PATH_PREFIXES = (
        "/api/billing",
        "/api/governance",
        "/api/jobs",
        "/api/prompts/analyze",
        "/api/prompts/optimize",
        "/api/analyze/",
    )
    ANALYTICS_PATH_PREFIXES = (
        "/api/analytics",
        "/api/metrics",
        "/ws/analytics",
    )
    EXEMPT_PATHS = (
        "/health",
        "/health/live",
        "/ready",
        "/metrics",
        "/docs",
        "/openapi.json",
    )

    def __init__(self, app: ASGIApp):
        super().__init__(app)
        self.payment_limit = max(1, int(os.getenv("BULKHEAD_PAYMENT_CONCURRENCY", "32")))
        self.analytics_limit = max(1, int(os.getenv("BULKHEAD_ANALYTICS_CONCURRENCY", "16")))
        self.acquire_timeout_s = float(os.getenv("BULKHEAD_ACQUIRE_TIMEOUT_S", "0.05"))
        self._semaphores: dict[str, asyncio.Semaphore] = {
            "payment": asyncio.Semaphore(self.payment_limit),
            "analytics": asyncio.Semaphore(self.analytics_limit),
        }

    @classmethod
    def lane_for_path(cls, path: str) -> str | None:
        if path in cls.EXEMPT_PATHS:
            return None
        if any(path.startswith(prefix) for prefix in cls.PAYMENT_PATH_PREFIXES):
            return "payment"
        if any(path.startswith(prefix) for prefix in cls.ANALYTICS_PATH_PREFIXES):
            return "analytics"
        return None

    async def dispatch(self, request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)

        lane = self.lane_for_path(request.url.path)
        if lane is None:
            return await call_next(request)

        semaphore = self._semaphores[lane]
        try:
            await asyncio.wait_for(semaphore.acquire(), timeout=self.acquire_timeout_s)
        except asyncio.TimeoutError:
            logger.warning("Bulkhead saturated: lane=%s path=%s", lane, request.url.path)
            return Response(
                status_code=429,
                content=f"{lane.title()} lane busy",
                headers={"Retry-After": "1"},
            )
        except Exception:
            logger.exception("Bulkhead acquire failed: lane=%s path=%s", lane, request.url.path)
            return Response(status_code=503, content="Service temporarily unavailable")

        try:
            response = await call_next(request)
            try:
                response.headers["X-Bulkhead-Lane"] = lane
            except Exception:
                pass
            return response
        finally:
            semaphore.release()