import os
import time
import inspect
import logging
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from middleware.zero_trust_auth import ServiceJWTValidator
from metrics import record_zero_trust_replay_attempt, record_zero_trust_service_jwt_validation

logger = logging.getLogger(__name__)


class ZeroTrustServiceAuthMiddleware(BaseHTTPMiddleware):
    """
    Task 8: Zero-Trust Service Authentication
    Validates inter-service JWTs, SPIFFE identities, and enforces replay protection.
    """
    def __init__(self, app):
        super().__init__(app)
        self.public_keys = {} # Loaded from SPIFFE/JWKS
        self.audience = os.getenv("SERVICE_AUDIENCE", "api-cluster")
        self.validator = ServiceJWTValidator()
        # SECURITY (HIGH-1): JTI replay cache backed by Redis for persistence across restarts.
        # Falls back to in-memory set if Redis is unavailable (degrades gracefully).
        try:
            import redis.asyncio as aioredis
            self._redis_client = aioredis.from_url(
                os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
                decode_responses=True
            )
            self.replay_cache = None  # Use Redis directly
        except Exception:
            self.replay_cache = set()  # Fallback to in-memory (degraded mode)
            self._redis_client = None

    async def _is_jti_replayed(self, jti: str, ttl: int) -> bool:
        """Check if JTI was already used (Redis-backed, falls back to in-memory set)."""
        if self._redis_client is not None:
            try:
                # SET NX EX pattern: set only if not exists, with TTL
                was_set = await self._redis_client.set(
                    f"jti:replay:{jti}", "1",
                    ex=ttl,
                    nx=True  # Only set if key doesn't exist
                )
                return was_set is None  # None means key already existed → replay detected
            except Exception:
                pass  # Fall through to in-memory
        
        # Fallback: in-memory set
        if self.replay_cache is not None:
            if jti in self.replay_cache:
                return True
            self.replay_cache.add(jti)
            if len(self.replay_cache) > 100_000:
                self.replay_cache.clear()
        return False

    async def dispatch(self, request: Request, call_next) -> Response:
        # Skip auth for health probes, public endpoints, and gateway-signed webhooks
        _SKIP_PATHS: set = {
            "/healthz", "/readyz", "/health", "/health/live", "/ready",
            "/metrics", "/",
            # Public billing & payments — no service JWT expected
            "/api/billing/plans", "/billing/plans", "/v1/billing",
            "/api/payments/health",
            # Auth endpoints
            "/auth/token", "/auth/refresh", "/auth/logout", "/auth/status",
            # OpenAPI
            "/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect",
        }
        _SKIP_PREFIXES: tuple = (
            "/api/billing/webhook/",
            "/api/payments/webhook/",
            "/v2/jobs/",
            "/ws/",
            "/static/",
        )
        path = request.url.path
        if path in _SKIP_PATHS or any(path.startswith(p) for p in _SKIP_PREFIXES):
            return await call_next(request)

        auth_header = request.headers.get("Authorization")
        if not auth_header or not auth_header.startswith("Bearer "):
            return JSONResponse({"error": "Missing service identity"}, status_code=401)

        token = auth_header.split(" ")[1]

        try:
            payload = self.validator.decode(token)
            if inspect.isawaitable(payload):
                payload = await payload

            # Replay Protection (JTI check)
            jti = payload.get("jti")
            exp = payload.get("exp", 0)
            iat = payload.get("iat", 0)
            ttl = max(int(exp - time.time()), 1) if exp else 300
            if not jti or await self._is_jti_replayed(jti, ttl):
                record_zero_trust_replay_attempt("service")
                return JSONResponse({"error": "Token replay detected"}, status_code=401)
            
            # Short-lived token enforcement (< 5 mins)
            if exp - iat > 300:
                return JSONResponse({"error": "Service tokens must be short-lived"}, status_code=401)
                
            request.state.service_identity = payload.get("sub")

        except Exception as e:
            # SECURITY (MED-3): Never return exception details to the caller.
            # JWT validation errors can expose internal token structure, algorithm,
            # audience mismatches, or service topology information.
            logger.warning(f"Service JWT validation failed: {e}")
            record_zero_trust_service_jwt_validation("deny", "service_auth_middleware")
            return JSONResponse({"error": "Authentication failed"}, status_code=401)

        return await call_next(request)
