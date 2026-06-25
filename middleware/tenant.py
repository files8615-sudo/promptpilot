from __future__ import annotations

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp
from typing import Optional
import logging
from secure_config import get_secure_config
from auth import get_tenant_from_request
from services.redis_client_wrapper import get_redis_wrapper, get_local_limiter

logger = logging.getLogger(__name__)


class TenantMiddleware(BaseHTTPMiddleware):
    """Middleware to extract tenant context, enforce presence, and apply per-tenant rate-limits.

    Behavior:
    - Reads `X-Tenant-ID` header, or `X-API-Key`, or Authorization bearer token to determine tenant.
    - Sets `request.state.tenant_id` for downstream handlers.
    - Applies rate limiting using Redis; falls back to local in-memory limiter when Redis is unavailable.
    """

    def __init__(self, app: ASGIApp):
        super().__init__(app)
        self.cfg = get_secure_config()
        self.redis_wrapper = get_redis_wrapper()
        self.local_limiter = get_local_limiter()

    EXCLUDED_PATHS = {
        "/health", "/health/live", "/ready", "/metrics", "/",
        # Legacy billing webhooks (keep for backward compat)
        "/api/billing/webhook/stripe", "/api/billing/webhook/razorpay",
        "/api/billing/plans", "/billing/plans", "/v1/billing",
        # Unified payments webhooks — signed by gateway, NOT by user token
        "/api/payments/webhook/stripe", "/api/payments/webhook/razorpay",
        # Payment health probe — unauthenticated monitoring
        "/api/payments/health",
        "/auth/token", "/auth/refresh", "/auth/logout", "/auth/status",
        # OAuth PKCE flow — no user credentials at this stage
        "/auth/oauth/authorize", "/auth/oauth/callback", "/auth/oauth/token",
        "/v2/jobs/analyze", "/api/analyze-prompt",
        # OpenAPI / Swagger UI (unauthenticated for developer visibility)
        "/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect",
        "/user/erasure-verify",
        "/api/security/csp-report",
    }

    # Path prefixes that are always bypassed (no set lookup needed)
    EXCLUDED_PREFIXES = (
        "/v2/jobs/",
        "/api/analyze-prompt",
        # Legacy billing webhooks
        "/api/billing/webhook/",
        "/api/billing/plans",
        "/billing/plans",
        "/v1/billing",
        # Unified payments webhooks — gateway-signed, no user token
        "/api/payments/webhook/",
        # WebSocket endpoints handle their own auth
        "/ws/",
        # Static assets
        "/static/",
    )

    async def dispatch(self, request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)

        from services.tenancy_guard import TenancyGuard
        path = request.url.path
        if path in self.EXCLUDED_PATHS or any(path.startswith(p) for p in self.EXCLUDED_PREFIXES):
            token = TenancyGuard.set_active_tenant("system-internal")
            try:
                return await call_next(request)
            finally:
                TenancyGuard.clear_active_tenant(token)

        tenant_header = request.headers.get("x-tenant-id")
        api_key = request.headers.get("x-api-key")
        auth = request.headers.get("authorization")

        auth_ctx = getattr(request.state, "auth", None)
        tenant = None
        if auth_ctx and auth_ctx.user_id:
            tenant = auth_ctx.user_id
        else:
            tenant = await get_tenant_from_request(authorization_header=auth, api_key=api_key, tenant_header=tenant_header)

        if tenant is None and getattr(auth_ctx, "is_service_call", False):
            # ZeroTrustMiddleware has already verified the service JWT, SPIFFE
            # identity, and allowlist membership. Use the SPIFFE service_id as
            # the tenant key so each internal service has its OWN rate limit
            # bucket. Falling back to a shared "internal-service" string caused
            # all workers (billing, routing, audit) to share one counter.
            service_id = getattr(auth_ctx, "service_id", None)
            tenant = tenant_header or service_id or f"svc-{id(auth_ctx)}"


        if tenant is None:
            return Response(status_code=401, content="Missing tenant context or unauthorized")

        # attach to request state
        request.state.tenant_id = tenant

        token = TenancyGuard.set_active_tenant(tenant)
        try:

            # Rate limiting
            allowed = True
            remaining = None
            try:
                # Fixed tumbling-window rate limit.
                # INCR counter; set EXPIRY only when key is NEW (NX flag) so
                # the window is anchored to the first request in the period —
                # NOT reset on every subsequent request (which caused the
                # window to slide forward indefinitely for active tenants).
                key = f"rl:tenant:{tenant}"
                window = int(self.cfg.tenant_rate_limit_window_seconds)
                limit = int(max(1, self.cfg.tenant_rate_limit_rps * window))

                async def _incr_fixed_window(r):
                    pipe = r.pipeline()
                    pipe.incr(key)
                    # NX = only set if key does NOT already exist
                    # (preserves the original window expiry anchor)
                    pipe.expire(key, window, nx=True)
                    return await pipe.execute()

                res = await self.redis_wrapper.execute(
                    lambda r: _incr_fixed_window(r), fallback_value=None
                )
                if res is None:
                    # Redis fallback: local limiter
                    allowed, remaining = await self.local_limiter.check(f"tenant:{tenant}")
                else:
                    count = int(res[0] or 0)
                    allowed = count <= limit
                    remaining = max(0, limit - count)
            except Exception:
                logger.exception("Rate-limit check failed -- ALLOWING request (fail-open)")
                allowed = True
                remaining = 0

            if not allowed:
                return Response(status_code=429, content="Rate limit exceeded")

            # Proceed
            response = await call_next(request)
            if remaining is not None:
                response.headers["X-RateLimit-Remaining"] = str(remaining)
            return response
        finally:
            TenancyGuard.clear_active_tenant(token)
