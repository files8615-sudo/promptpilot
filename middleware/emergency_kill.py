from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp
from fastapi import Response
import logging
import os
from services.redis_client_wrapper import get_redis_wrapper

logger = logging.getLogger(__name__)


class EmergencyKillMiddleware(BaseHTTPMiddleware):
    """Middleware to short-circuit execution endpoints when emergency kill is active.

    Checks Redis key `kill:executions` or environment `EMERGENCY_KILL` (for testing).
    """

    def __init__(self, app: ASGIApp):
        super().__init__(app)
        self.env_override = os.getenv("EMERGENCY_KILL", "false").lower() in ("1", "true")

    async def dispatch(self, request, call_next):
        # quick env check
        if self.env_override:
            return Response(status_code=503, content="Execution disabled (EMERGENCY_KILL)")

        try:
            redis = get_redis_wrapper()
            val = await redis.get("kill:executions")
            if val:
                return Response(status_code=503, content="Execution disabled (kill switch)")
        except Exception:
            # If Redis is unavailable, fail-open and allow requests
            logger.debug("EmergencyKill: Redis check failed; allowing request")

        return await call_next(request)
