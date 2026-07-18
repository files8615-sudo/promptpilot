"""
Zero-Trust Auth Middleware — Production Grade

Implements:
  1. Service JWT validation (SPIRE-issued JWT-SVIDs)
  2. User JWT validation — delegated to canonical auth.py::verify_token()
     (Supabase JWKS, two-tier Redis+in-process cache, key rotation)
  3. API key validation via x-api-key header — delegated to auth_service
  4. Replay protection (jti + Redis deduplication)
  5. Request signing verification (HMAC-SHA256 body digest)
  6. mTLS client certificate extraction and SPIFFE ID verification
  7. CSP / security header injection
  8. Structured audit emission on every auth event
  9. [G-AUTH-2] Rate-limiting on auth endpoints (sliding window, Redis-backed)

"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, Set, Awaitable
from config.settings import get_settings
from services.runtime_topology import should_skip_heavy_startup

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from metrics import (
    observe_zero_trust_auth_latency,
    record_zero_trust_privilege_escalation,
    record_zero_trust_rejection,
    record_zero_trust_replay_attempt,
    record_zero_trust_service_jwt_validation,
    record_zero_trust_signature_mismatch,
    record_zero_trust_spire_availability,
    record_zero_trust_spiffe_failure,
)

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────────────────
# SECURITY FIX: Migrate from os.getenv() to centralized Settings object

_settings = get_settings()

SPIFFE_TRUST_DOMAIN  = _settings.get_env("SPIFFE_TRUST_DOMAIN", "spiffe://ai-saas.prod")
JWT_AUDIENCE         = _settings.get_env("JWT_AUDIENCE", "ai-saas-api")
JTI_TTL_SECONDS      = int(_settings.get_env("JTI_TTL_SECONDS", "300"))    # 5 min replay window
REQUIRE_MTLS         = _settings.get_env("REQUIRE_MTLS", "true").lower() == "true"
HMAC_SIGNING_SECRET  = _settings.request_signing_secret
_TRUSTED_SERVICE_IDS = {
    value.strip()
    for value in _settings.get_env("TRUSTED_INTERNAL_SERVICE_SPIFFE_IDS", "").split(",")
    if value.strip()
}
_REQUIRED_SIGNATURE_PREFIXES = tuple(
    value.strip()
    for value in _settings.get_env("ZERO_TRUST_HMAC_REQUIRED_PREFIXES", "/api/internal/").split(",")
    if value.strip()
)

# Paths that skip auth entirely (health / infra)
# SECURITY NOTES:
#   ZT-M1: MFA paths are intentionally NOT listed here. They already require a
#   valid Bearer token inside their route handlers (_require_authenticated_user).
#   Listing them as PUBLIC would disable rate-limiting at the middleware layer
#   and enable unauthenticated DoS. Route handlers enforce auth, not this list.
#
#   OBS-M1: /metrics is intentionally NOT listed here. Access is controlled by
#   Kubernetes NetworkPolicy (k8s/06-prometheus-netpol.yaml) at the network
#   layer, which restricts scraping to the Prometheus pod CIDR only. External
#   callers receive 401 from the auth middleware.
PUBLIC_PATHS: Set[str] = {
    "/",
    "/health",
    "/healthz",
    "/health/live",
    "/ready",
    "/readyz",
    "/openapi.json",
    "/docs",
    "/redoc",
    "/docs/oauth2-redirect",
    "/favicon.ico",
    "/internal/metrics",
    "/api/internal/metrics",
    "/api/payments/health",
    "/api/billing/plans",
    "/billing/plans",
    "/v1/billing",
    "/user/erasure-verify",
    "/api/security/csp-report",
    # G-AUTH-2: Auth paths moved to RATE_LIMITED_AUTH_PATHS below so they
    # receive middleware-level rate limiting without requiring a JWT.
}

# G-AUTH-2: Auth paths that are public (no JWT needed) but MUST be rate-limited
# to prevent brute-force / credential-stuffing attacks.  They skip JWT auth but
# still pass through the middleware so rejections are counted in Prometheus.
RATE_LIMITED_AUTH_PATHS: Dict[str, int] = {
    # path -> requests-per-minute limit per IP
    "/auth/token":           20,
    "/auth/refresh":         20,
    "/auth/logout":          30,
    "/auth/status":          60,
    "/auth/oauth/authorize": 10,
    "/auth/oauth/callback":  10,
}
PUBLIC_PREFIXES: tuple[str, ...] = (
    "/ws/",
    "/static/",
    "/api/payments/webhook/",
    "/api/billing/webhook/",
    "/internal/chaos/",
)
SERVICE_ONLY_PREFIXES: tuple[str, ...] = ("/api/internal/",)

# Security headers injected on every response
# F-18 FIX: Removed 'unsafe-inline' from style-src — use external stylesheets instead.
SECURITY_HEADERS = {
    "Strict-Transport-Security":   "max-age=63072000; includeSubDomains; preload",
    "X-Content-Type-Options":      "nosniff",
    "X-Frame-Options":             "DENY",
    "X-XSS-Protection":            "1; mode=block",
    "Referrer-Policy":             "strict-origin-when-cross-origin",
    "Permissions-Policy":          "geolocation=(), microphone=(), camera=()",
    "Cache-Control":               "no-store, no-cache, must-revalidate",
    "Pragma":                      "no-cache",
    "Content-Security-Policy": (
        "default-src 'none'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "font-src 'self'; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self';"
    ),
    "Cross-Origin-Opener-Policy":   "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Embedder-Policy": "require-corp",
}


# ── Path helpers ───────────────────────────────────────────────────────────

def _is_public_path(path: str) -> bool:
    return path in PUBLIC_PATHS or path in RATE_LIMITED_AUTH_PATHS or any(path.startswith(p) for p in PUBLIC_PREFIXES)


def _is_service_only_path(path: str) -> bool:
    return any(path.startswith(prefix) for prefix in SERVICE_ONLY_PREFIXES)


def _requires_request_signature(path: str) -> bool:
    return bool(HMAC_SIGNING_SECRET) and any(
        path.startswith(prefix) for prefix in _REQUIRED_SIGNATURE_PREFIXES
    )


def _classify_zero_trust_route(path: str) -> str:
    if path.startswith("/ws/"):
        return "websocket"
    if path.startswith("/internal/"):
        return "internal"
    if path.startswith("/api/payments/webhook/") or path.startswith("/api/billing/webhook/"):
        return "webhook"
    if path in PUBLIC_PATHS:
        return "public"
    if path.startswith("/api/internal/"):
        return "internal_service"
    return "api"


def _normalize_rejection_reason(detail: object) -> str:
    message = str(detail).lower()
    if "signature" in message:
        return "invalid_signature"
    if "spiffe" in message:
        return "spiffe_failure"
    if "spire workload api unavailable" in message:
        return "spire_unavailable"
    if "jwt-svid validation unavailable" in message:
        return "spire_validation_unavailable"
    if "untrusted service identity" in message:
        return "service_identity_mismatch"
    if "malformed service jwt" in message:
        return "malformed_service_jwt"
    if "replay" in message:
        return "replay"
    if "expired" in message:
        return "expired_token"
    if "missing service" in message:
        return "missing_service_auth"
    if "missing authentication" in message:
        return "missing_auth"
    if "invalid api key" in message:
        return "invalid_api_key"
    if "jti" in message:
        return "missing_jti"
    if "internal authentication error" in message:
        return "internal_error"
    return "auth_denied"


# ── Auth Endpoint Rate Limiter (G-AUTH-2) ─────────────────────────────────

class AuthRateLimiter:
    """
    G-AUTH-2: Sliding-window rate limiter for auth endpoints.

    Uses a Redis INCR + EXPIRE pipeline to count requests per (IP, path)
    within a 60-second window.  Each path has its own limit defined in
    RATE_LIMITED_AUTH_PATHS.

    Fail-open on Redis unavailability: losing rate-limiting for a moment
    is preferable to locking every user out of login during a Redis outage.
    The CRITICAL log ensures ops are paged.
    """

    def __init__(self, redis=None) -> None:
        self._redis = redis

    async def check(self, path: str, client_ip: str) -> None:
        """Raise HTTP 429 if the per-IP rate limit for this path is exceeded."""
        limit = RATE_LIMITED_AUTH_PATHS.get(path)
        if not limit:
            return  # path not rate-limited

        if not self._redis:
            logger.critical(
                "auth_rate_limiter.redis_unavailable path=%s ip=%s — "
                "rate limiting disabled (fail-open). Restore Redis.",
                path, client_ip,
            )
            return  # fail-open: allow the request

        # Key: per-IP per-path per-minute window
        window_key = f"rl:auth:{path}:{client_ip}:{int(time.time() // 60)}"
        try:
            results = await self._redis.pipeline().incr(window_key).expire(window_key, 70).execute()
            count = results[0] if results else 0
        except Exception as exc:
            logger.warning("auth_rate_limiter Redis error path=%s: %s — allowing", path, exc)
            return  # fail-open on command error

        if count > limit:
            record_zero_trust_rejection("auth_rate_limit", path)
            logger.warning(
                "auth_rate_limit.exceeded path=%s ip=%s count=%d limit=%d",
                path, client_ip, count, limit,
            )
            raise HTTPException(
                status_code=429,
                detail={
                    "error": "rate_limit_exceeded",
                    "message": "Too many requests. Please slow down.",
                    "retry_after": 60,
                },
                headers={"Retry-After": "60"},
            )


# ── Data classes ───────────────────────────────────────────────────────────

@dataclass
class AuthContext:
    """Attached to request.state.auth after successful validation."""
    user_id:       Optional[str]
    service_id:    Optional[str]    # SPIFFE ID if service-to-service
    # F-11 WARNING: plan_code comes from the JWT 'plan' claim and MUST NOT
    # be used as the authoritative billing gate. Always re-validate against
    # the database subscription record for enforcement decisions.
    plan_code:     str
    jti:           str              # JWT ID (replay-safe)
    issued_at:     float
    expires_at:    float
    spiffe_id:     Optional[str]    # from mTLS cert SAN
    is_service_call: bool
    request_id:    str
    # F-06: API key scopes — populated from ApiKey.scopes during key resolution.
    # Empty list means no scope restrictions were enforced at middleware level.
    scopes:        list = None
    tenant_id:     Optional[str] = None

    def __post_init__(self):
        if self.scopes is None:
            self.scopes = []


# ── JWT Validator ──────────────────────────────────────────────────────────
# Delegates entirely to auth.py::verify_token() — the single canonical
# validation path (Supabase JWKS, two-tier cache, key rotation support).
# The static PEM path has been removed; JWT_PUBLIC_KEY_PEM is no longer used.

class JWTValidator:
    """Thin wrapper that delegates JWT validation to the canonical auth module."""

    async def decode(self, token: str) -> Dict[str, Any]:
        """Validate a user JWT via auth.py verify_token (Supabase JWKS path)."""
        from auth import verify_token as _verify_token
        try:
            claims = await _verify_token(token)
        except Exception as exc:
            logger.debug("JWT validation error: %s", exc)
            raise HTTPException(401, "Invalid token")
        if claims is None:
            raise HTTPException(401, "Invalid token")
        if not claims.get("sub"):
            raise HTTPException(401, "JWT missing sub claim")
        return claims


# ── Service JWT Validator ──────────────────────────────────────────────────

class ServiceJWTValidator:
    """
    Validates SPIRE-issued JWT-SVIDs for service-to-service calls.
    Accepts X-Service-Token header with SPIFFE JWT-SVID.
    """

    def decode(self, token: str) -> Dict[str, Any]:
        """Validate a SPIRE JWT-SVID through SPIRE only."""
        if not token or token.count(".") != 2:
            record_zero_trust_service_jwt_validation("deny", "malformed")
            logger.warning("security.service_jwt.deny reason=malformed outcome=fail_closed")
            raise HTTPException(401, "Malformed service JWT-SVID")

        try:
            return self._validate_via_workload_api(token)
        except HTTPException:
            raise
        except Exception as exc:
            record_zero_trust_service_jwt_validation("deny", "internal_error")
            logger.exception("security.service_jwt.deny reason=internal_error outcome=fail_closed")
            raise HTTPException(401, "Service JWT validation failed") from exc

    def _validate_via_workload_api(self, token: str) -> Dict[str, Any]:
        try:
            from pyspiffe.workloadapi.default_workload_api_client import DefaultWorkloadApiClient

            client = DefaultWorkloadApiClient()
            record_zero_trust_spire_availability("available")
            validator = getattr(client, "validate_jwt_svid", None)
            if not callable(validator):
                record_zero_trust_service_jwt_validation("deny", "spire_validator_missing")
                logger.critical(
                    "security.spire.validation_unavailable "
                    "reason=validate_jwt_svid_missing outcome=fail_closed"
                )
                raise HTTPException(401, "SPIRE JWT-SVID validation unavailable")

            try:
                jwt_svid = validator(token, audience=[JWT_AUDIENCE])
            except TypeError:
                jwt_svid = validator(token, [JWT_AUDIENCE])

            claims = self._claims_from_validated_svid(jwt_svid)
            service_id = str(claims.get("sub") or claims.get("spiffe_id") or "")
            if not service_id.startswith("spiffe://"):
                record_zero_trust_service_jwt_validation("deny", "malformed_spiffe")
                logger.warning(
                    "security.service_jwt.deny reason=malformed_spiffe outcome=fail_closed"
                )
                raise HTTPException(401, "JWT sub is not a SPIFFE ID")

            record_zero_trust_service_jwt_validation("allow", "validated_by_spire")
            logger.info(
                "security.service_jwt.allow reason=validated_by_spire service_id=%s",
                service_id,
            )
            return claims
        except ImportError:
            record_zero_trust_spire_availability("unavailable")
            record_zero_trust_service_jwt_validation("deny", "spire_unavailable")
            logger.critical("security.spire.unavailable reason=pyspiffe_missing outcome=fail_closed")
            raise HTTPException(401, "SPIRE workload API unavailable; service JWT rejected")
        except HTTPException:
            raise
        except Exception as exc:
            record_zero_trust_service_jwt_validation("deny", "spire_validation_failed")
            logger.warning(
                "security.service_jwt.deny reason=spire_validation_failed outcome=fail_closed error=%s",
                exc,
            )
            raise HTTPException(401, "Service JWT validation failed") from exc

    @staticmethod
    def _claims_from_validated_svid(jwt_svid: Any) -> Dict[str, Any]:
        if isinstance(jwt_svid, dict):
            return jwt_svid
        claims = getattr(jwt_svid, "claims", None)
        if isinstance(claims, dict):
            return claims
        spiffe_id = getattr(jwt_svid, "spiffe_id", None)
        if spiffe_id:
            result = {"sub": str(spiffe_id)}
            for attr in ("jti", "exp", "iat", "aud"):
                value = getattr(jwt_svid, attr, None)
                if value is not None:
                    result[attr] = value
            return result
        raise HTTPException(401, "SPIRE JWT-SVID validation returned no claims")


# ── Replay Protection ──────────────────────────────────────────────────────

class ReplayGuard:
    """
    Prevents JWT replay attacks using Redis-backed jti set.
    jti stored for JTI_TTL_SECONDS (default: 5 minutes).
    """

    def __init__(self, redis=None) -> None:
        self._redis = redis

    async def check_and_mark(self, jti: str, expires_at: float) -> None:
        if not self._redis:
            # FAIL CLOSED: replay protection is a security control.
            # Silently bypassing it when Redis is down allows stolen tokens to
            # be replayed without restriction during an outage.
            # Emit observable signal and block the request rather than allow.
            logger.critical(
                "replay_guard.redis_unavailable jti=%s — blocking request (fail-closed). "
                "Restore Redis connectivity to resume normal auth.",
                jti,
            )
            # FAIL CLOSED — no env-var escape hatch.
            # Replay protection is a hard security control; bypassing it during
            # a Redis outage allows stolen tokens to be replayed without limit.
            # Return 503 so clients retry; do NOT allow the request through.
            record_zero_trust_replay_attempt("redis_down")
            raise HTTPException(503, "Auth service temporarily unavailable — please retry")

        key = f"jti:{jti}"
        try:
            was_set = await self._redis.set(key, "1", nx=True, ex=JTI_TTL_SECONDS)
            if not was_set:
                logger.warning("replay_attempt jti=%s", jti)
                record_zero_trust_replay_attempt("jwt")
                raise HTTPException(401, "Token replay detected")
        except HTTPException:
            raise
        except Exception as e:
            # Redis command failed after connection was established.
            # Fail closed here too: log and block.
            logger.error("ReplayGuard redis command error: %s — blocking request", e)
            record_zero_trust_replay_attempt("redis_error")
            raise HTTPException(503, "Auth service temporarily unavailable — please retry")



# ── Request Body Signing ───────────────────────────────────────────────────

class RequestSigningVerifier:
    """Verifies X-Signature header: HMAC-SHA256(body, secret)."""

    def verify(self, body: bytes, signature_header: str) -> bool:
        # F-14 FIX: HMAC secret is required when a signature header is present.
        # If the secret is not configured but the header exists, REJECT (fail-closed).
        # A missing secret is a configuration error — do not silently allow.
        if not HMAC_SIGNING_SECRET:
            logger.error(
                "security.request_signing.fail_closed "
                "reason=REQUEST_SIGNING_SECRET_not_configured "
                "outcome=rejected"
            )
            return False
        try:
            expected = hmac.new(
                HMAC_SIGNING_SECRET.encode(),
                body,
                hashlib.sha256,
            ).hexdigest()
            provided = signature_header.replace("sha256=", "")
            return hmac.compare_digest(expected, provided)
        except Exception:
            return False


# ── mTLS SPIFFE verifier ───────────────────────────────────────────────────

# F-05: Trusted proxy header for XFCC validation.
# Set this to the internal IP range of your mTLS-terminating proxy (e.g. Envoy, Nginx).
# Only requests from these IPs will have their X-Forwarded-Client-Cert header trusted.
# If empty, XFCC is always distrusted from the network edge.
_TRUSTED_PROXY_CIDRS_RAW = _settings.get_env("TRUSTED_PROXY_CIDRS", "")


def _is_trusted_proxy(client_host: str) -> bool:
    """Return True if the client is a known trusted proxy (XFCC relay)."""
    if not _TRUSTED_PROXY_CIDRS_RAW:
        # No trusted proxies configured — reject XFCC entirely.
        return False
    # Loopback is always trusted (sidecar/pod-local proxies).
    if client_host in ("127.0.0.1", "::1", "localhost"):
        return True
    try:
        import ipaddress
        addr = ipaddress.ip_address(client_host)
        for cidr_str in _TRUSTED_PROXY_CIDRS_RAW.split(","):
            cidr_str = cidr_str.strip()
            if cidr_str and addr in ipaddress.ip_network(cidr_str, strict=False):
                return True
    except Exception:
        pass
    return False


class SPIFFEVerifier:
    """Extracts and validates SPIFFE IDs from mTLS client certificates."""

    DEFAULT_ALLOWED_SPIFFE_IDS = {
        f"{SPIFFE_TRUST_DOMAIN}/ns/ai-saas/sa/api-service",
        f"{SPIFFE_TRUST_DOMAIN}/ns/ai-saas/sa/worker-service",
        f"{SPIFFE_TRUST_DOMAIN}/ns/ai-saas/sa/payment-worker",
        f"{SPIFFE_TRUST_DOMAIN}/ns/ai-saas/sa/webhook-handler",
    }
    ALLOWED_SPIFFE_IDS = DEFAULT_ALLOWED_SPIFFE_IDS | _TRUSTED_SERVICE_IDS

    def extract_spiffe_id(self, request: Request) -> Optional[str]:
        # F-05 FIX: Only trust X-Forwarded-Client-Cert if it arrives from a
        # known trusted proxy. External clients can forge this header, which
        # would allow them to spoof SPIFFE identities.
        client_host = request.client.host if request.client else ""
        if not _is_trusted_proxy(client_host):
            # Not from a trusted proxy — ignore XFCC entirely.
            return None
        xfcc = request.headers.get("X-Forwarded-Client-Cert", "")
        if xfcc:
            for part in xfcc.split(";"):
                part = part.strip()
                if part.startswith("URI=spiffe://"):
                    return part[4:]
        return None

    def verify(self, spiffe_id: Optional[str]) -> bool:
        if not REQUIRE_MTLS:
            return True
        if not spiffe_id:
            return False
        return spiffe_id in self.ALLOWED_SPIFFE_IDS

    def verify_service_identity(self, service_id: Optional[str], spiffe_id: Optional[str]) -> bool:
        if not service_id or not service_id.startswith(f"{SPIFFE_TRUST_DOMAIN}/"):
            return False
        if service_id not in self.ALLOWED_SPIFFE_IDS:
            return False
        if REQUIRE_MTLS and service_id != spiffe_id:
            return False
        return True


# ── Audit Emitter ──────────────────────────────────────────────────────────

class AuthAuditEmitter:
    """Emits structured audit events for every auth decision."""

    def emit(
        self,
        event: str,
        request_id: str,
        path: str,
        method: str,
        user_id: Optional[str],
        service_id: Optional[str],
        decision: str,
        reason: Optional[str],
        latency_ms: float,
    ) -> None:
        record = {
            "ts":           datetime.now(timezone.utc).isoformat(),
            "event":        f"auth.{event}",
            "request_id":   request_id,
            "path":         path,
            "method":       method,
            "user_id":      user_id,
            "service_id":   service_id,
            "decision":     decision,
            "reason":       reason,
            "latency_ms":   round(latency_ms, 2),
        }
        if decision == "deny":
            logger.warning("auth.deny %s", record)
        else:
            logger.info("auth.allow %s", record)


# ── Main Middleware ────────────────────────────────────────────────────────

class ZeroTrustMiddleware(BaseHTTPMiddleware):
    """
    FastAPI/Starlette middleware implementing full zero-trust auth.

    Chain:
      1. Inject X-Request-ID
      2. Public path bypass
      3. HMAC signature check (internal paths)
      4. Service JWT (X-Service-Token + SPIFFE)
      5. User JWT (Authorization: Bearer) — via canonical auth.py
      6. API key (x-api-key header) — via auth_service
      7. Replay guard (jti dedup)
      8. Attach AuthContext to request.state.auth
      9. Inject security headers on response

    Test bypasses MUST NOT be added here. Use FastAPI dependency_overrides
    in test fixtures instead:
        app.dependency_overrides[get_current_user] = lambda: mock_user
    """

    def __init__(self, app, redis=None) -> None:
        super().__init__(app)
        self._jwt_validator    = JWTValidator()
        self._svc_validator    = ServiceJWTValidator()
        self._replay_guard     = ReplayGuard(redis=redis)
        self._spiffe_verifier  = SPIFFEVerifier()
        self._signing_verifier = RequestSigningVerifier()
        self._audit            = AuthAuditEmitter()
        # G-AUTH-2: Rate limiter for public-but-auth-sensitive endpoints.
        self._auth_rate_limiter = AuthRateLimiter(redis=redis)

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        t0 = time.monotonic()
        request_id = (
            getattr(request.state, "trace_id", None)
            or request.headers.get("X-Request-ID")
            or str(uuid.uuid4())
        )

        if request.method == "OPTIONS":
            response = await call_next(request)
            return self._inject_headers(response, request_id)

        path = request.url.path

        # Preserve trace correlation
        request.state.request_id = request_id
        if not getattr(request.state, "trace_id", None):
            request.state.trace_id = request_id

        # 1a. Rate-limited auth paths — public but brute-force protected (G-AUTH-2)
        if path in RATE_LIMITED_AUTH_PATHS:
            client_ip = request.client.host if request.client else "unknown"
            try:
                await self._auth_rate_limiter.check(path, client_ip)
            except HTTPException as exc:
                resp = JSONResponse(
                    status_code=exc.status_code,
                    content={"error": exc.detail, "request_id": request_id},
                )
                return self._inject_headers(resp, request_id)
            response = await call_next(request)
            observe_zero_trust_auth_latency(time.monotonic() - t0, "allow", path)
            return self._inject_headers(response, request_id)

        # 1b. Public / operational paths — bypass auth, inject security headers
        if _is_public_path(path):
            response = await call_next(request)
            observe_zero_trust_auth_latency(time.monotonic() - t0, "allow", path)
            return self._inject_headers(response, request_id)

        # Attach trust zone (used by require_zone() dependency)
        try:
            from trust_zones import attach_trust_zone
            attach_trust_zone(request)
        except HTTPException:
            raise
        except Exception:
            pass  # Trust zone enrichment is best-effort; auth is the gate

        # 2. Determine credential sources
        auth_header      = request.headers.get("Authorization", "")
        api_key_header   = request.headers.get("x-api-key", "")
        service_token    = request.headers.get("X-Service-Token", "")
        signature_header = request.headers.get("X-Signature", "")
        spiffe_id        = self._spiffe_verifier.extract_spiffe_id(request)


        auth_ctx: Optional[AuthContext] = None

        try:
            # ── CORS/signature enforcement (state-changing methods only) ──────
            # For POST/PUT/DELETE/PATCH: fail fast with a clear message when no
            # credential at all is present. This does NOT replace the full auth
            # check below — it is an early-exit optimisation for the common case.
            if request.method in ("POST", "PUT", "DELETE", "PATCH"):
                is_exempt = _is_public_path(path) or path in RATE_LIMITED_AUTH_PATHS
                has_any_credential = bool(
                    auth_header or service_token or signature_header or api_key_header
                )
                if not is_exempt and not has_any_credential:
                    record_zero_trust_rejection("missing_auth", path)
                    raise HTTPException(
                        401, "State-changing request lacks appropriate authentication headers"
                    )
                if _requires_request_signature(path) and not signature_header:
                    record_zero_trust_signature_mismatch(path)
                    raise HTTPException(401, "Missing request signature")

                if signature_header:
                    body = await request.body()
                    if not self._signing_verifier.verify(body, signature_header):
                        record_zero_trust_signature_mismatch(path)
                        raise HTTPException(401, "Invalid request signature")
                    request._receive = self._receive_from_body(body)

            # ── Credential resolution (ALL methods, ALL non-public paths) ─────
            # Auth enforcement is NOT limited to state-changing methods. GET/HEAD
            # requests to protected paths must also carry a valid credential.
            if service_token:
                if REQUIRE_MTLS and not self._spiffe_verifier.verify(spiffe_id):
                    record_zero_trust_spiffe_failure(path)
                    raise HTTPException(401, f"Untrusted SPIFFE ID: {spiffe_id}")

                claims = await self._maybe_await(self._svc_validator.decode(service_token))
                service_id = claims.get("sub")
                if not self._spiffe_verifier.verify_service_identity(service_id, spiffe_id):
                    record_zero_trust_spiffe_failure(path)
                    record_zero_trust_privilege_escalation("service_identity_mismatch", path)
                    logger.warning(
                        "security.privilege_escalation.deny reason=service_identity_mismatch "
                        "service_id=%s spiffe_id=%s path=%s request_id=%s",
                        service_id, spiffe_id, path, request_id,
                    )
                    raise HTTPException(401, f"Untrusted service identity: {service_id}")

                jti = claims.get("jti")
                if not jti:
                    raise HTTPException(401, "Service JWT missing jti claim")
                await self._replay_guard.check_and_mark(jti, claims.get("exp", 0))

                auth_ctx = AuthContext(
                    user_id=None,
                    service_id=service_id,
                    plan_code="service",
                    jti=jti,
                    issued_at=claims.get("iat", time.time()),
                    expires_at=claims.get("exp", 0),
                    spiffe_id=spiffe_id,
                    is_service_call=True,
                    request_id=request_id,
                )

            elif auth_header.startswith("Bearer "):
                token = auth_header[7:]
                claims = await self._maybe_await(self._jwt_validator.decode(token))

                # P2-2 FIX: Supabase does NOT include a jti claim in standard access tokens.
                # Hard-rejecting missing jti caused a complete authentication outage.
                # Synthesize a replay-safe JTI fingerprint from sub+iat+exp when absent —
                # these three fields together uniquely identify a token issuance and provide
                # equivalent replay protection for the JTI_TTL_SECONDS window.
                jti = claims.get("jti")
                if not jti:
                    sub = claims.get("sub", "")
                    iat = claims.get("iat", 0)
                    exp = claims.get("exp", 0)
                    import hashlib as _hl
                    jti = "syn-" + _hl.sha256(f"{sub}:{iat}:{exp}".encode()).hexdigest()[:32]
                    logger.debug(
                        "JWT missing jti — using synthetic replay token: sub=%s iat=%s exp=%s",
                        sub, iat, exp,
                    )

                await self._replay_guard.check_and_mark(jti, claims.get("exp", 0))

                auth_ctx = AuthContext(
                    user_id=claims.get("sub"),
                    service_id=None,
                    # F-11: plan_code from JWT is untrusted; use for fast-path only.
                    # Always validate against DB subscription for enforcement.
                    plan_code=claims.get("plan", "free"),
                    jti=jti,
                    issued_at=claims.get("iat", time.time()),
                    expires_at=claims.get("exp", 0),
                    spiffe_id=spiffe_id,
                    is_service_call=False,
                    request_id=request_id,
                    scopes=[],  # JWT path: scope checked by route-level dependencies
                    tenant_id=claims.get("tenant_id"),
                )

            elif api_key_header:
                from services.auth_service import _resolve_api_key_to_auth_context
                # F-06: Pass scopes through so middleware can populate AuthContext
                auth_ctx = await _resolve_api_key_to_auth_context(
                    api_key_header, request_id, spiffe_id
                )
                if auth_ctx is None:
                    record_zero_trust_rejection("invalid_api_key", path)
                    raise HTTPException(401, "Invalid API key")

                # Fire-and-forget audit log (P1-3)
                try:
                    from services.audit_service import record_key_usage_fire_and_forget
                    from services.auth_service import _extract_key_prefix
                    key_prefix = _extract_key_prefix(api_key_header)
                    asyncio.ensure_future(record_key_usage_fire_and_forget(
                        key_prefix=key_prefix,
                        user_id=auth_ctx.user_id,
                        ip=request.client.host if request.client else None,
                        user_agent=request.headers.get("user-agent"),
                        endpoint=path,
                        method=request.method,
                        success=True,
                    ))
                except Exception:
                    pass  # audit is best-effort

            elif _is_service_only_path(path):
                raise HTTPException(401, "Missing service authentication credential")

            else:
                raise HTTPException(401, "Missing authentication credential")

            if _is_service_only_path(path) and not auth_ctx.is_service_call:
                raise HTTPException(403, "Service authentication required")

            request.state.auth = auth_ctx
            latency_seconds = time.monotonic() - t0
            observe_zero_trust_auth_latency(latency_seconds, "allow", path)
            self._audit.emit(
                "request", request_id, path, request.method,
                auth_ctx.user_id, auth_ctx.service_id, "allow", None, latency_seconds * 1000,
            )

            response = await call_next(request)
            return self._inject_headers(response, request_id)

        except HTTPException as exc:
            record_zero_trust_rejection(_normalize_rejection_reason(exc.detail), path)
            latency_seconds = time.monotonic() - t0
            observe_zero_trust_auth_latency(latency_seconds, "deny", path)
            self._audit.emit(
                "denied", request_id, path, request.method,
                None, None, "deny", exc.detail, latency_seconds * 1000,
            )
            resp = JSONResponse(
                status_code=exc.status_code,
                content={"error": exc.detail, "request_id": request_id},
            )
            return self._inject_headers(resp, request_id)

        except Exception:
            logger.exception("auth_middleware.error request_id=%s", request_id)
            record_zero_trust_rejection("internal_error", path)
            latency_seconds = time.monotonic() - t0
            observe_zero_trust_auth_latency(latency_seconds, "deny", path)
            resp = JSONResponse(
                status_code=500,
                content={"error": "Internal authentication error", "request_id": request_id},
            )
            return self._inject_headers(resp, request_id)

    @staticmethod
    def _inject_headers(response: Response, request_id: str) -> Response:
        for k, v in SECURITY_HEADERS.items():
            response.headers[k] = v
        response.headers["X-Request-ID"] = request_id
        for h in ("server", "x-powered-by", "x-aspnet-version"):
            if h in response.headers:
                del response.headers[h]
        return response

    @staticmethod
    async def _maybe_await(value: Any) -> Any:
        if inspect.isawaitable(value):
            return await value
        return value

    @staticmethod
    def _receive_from_body(body: bytes) -> Callable:
        consumed = False

        async def receive() -> Dict[str, Any]:
            nonlocal consumed
            if consumed:
                return {"type": "http.request", "body": b"", "more_body": False}
            consumed = True
            return {"type": "http.request", "body": body, "more_body": False}

        return receive


# ── Service JWT Issuer (for internal calls) ───────────────────────────────

class ServiceJWTIssuer:
    """
    Issues short-lived JWT-SVIDs for service-to-service calls.
    In production these are issued by SPIRE. This helper is only for
    explicitly configured non-production token issuance.
    TTL: 5 minutes (aligns with JTI_TTL_SECONDS).
    """

    def __init__(self) -> None:
        self._private_key = self._load_private_key()

    def _load_private_key(self):
        try:
            pem = os.getenv("SERVICE_JWT_PRIVATE_KEY_PEM", "")
            if not pem:
                return None
            from cryptography.hazmat.primitives.serialization import load_pem_private_key
            return load_pem_private_key(pem.encode(), password=None)
        except Exception as e:
            logger.error("ServiceJWTIssuer key load error: %s", e)
            return None

    # F-12: Allowlist of valid service names that may be issued tokens.
    # service_name is embedded in the SPIFFE ID sub claim — never accept arbitrary input.
    _ALLOWED_SERVICE_NAMES: frozenset = frozenset({
        "api-service",
        "worker-service",
        "payment-worker",
        "webhook-handler",
    })

    def issue(self, service_name: str, audience: str, ttl_s: int = 300) -> str:
        # F-12 FIX: Validate service_name against an explicit allowlist.
        # Arbitrary service_name would allow SPIFFE ID injection.
        if service_name not in self._ALLOWED_SERVICE_NAMES:
            raise ValueError(
                f"service_name {service_name!r} is not in the allowed service name list. "
                f"Allowed: {sorted(self._ALLOWED_SERVICE_NAMES)}"
            )
        if not self._private_key:
            raise RuntimeError("SERVICE_JWT_PRIVATE_KEY_PEM not configured")
        import jwt
        now = int(time.time())
        payload = {
            "iss": f"{SPIFFE_TRUST_DOMAIN}",
            "sub": f"{SPIFFE_TRUST_DOMAIN}/ns/ai-saas/sa/{service_name}",
            "aud": [audience],
            "iat": now,
            "exp": now + ttl_s,
            "jti": str(uuid.uuid4()),
        }
        return jwt.encode(payload, self._private_key, algorithm="RS256")


# ── FastAPI dependencies ───────────────────────────────────────────────────

async def require_auth(request: Request) -> AuthContext:
    """FastAPI dependency: raises 401 if no AuthContext attached."""
    auth: Optional[AuthContext] = getattr(request.state, "auth", None)
    if not auth:
        raise HTTPException(401, "Authentication required")
    return auth


async def require_service_auth(request: Request) -> AuthContext:
    """FastAPI dependency: only allows service-to-service calls."""
    auth = await require_auth(request)
    if not auth.is_service_call:
        raise HTTPException(403, "Service authentication required")
    return auth


# ── CSP builder (per-endpoint customisation) ──────────────────────────────

def build_csp(
    allow_inline_scripts: bool = False,
    allow_frame: bool = False,
    extra_connect_src: Optional[list] = None,
) -> str:
    """Build a customised Content-Security-Policy header."""
    scripts = "'self'" + (" 'unsafe-inline'" if allow_inline_scripts else "")
    frames  = "self" if allow_frame else "none"
    connect = " ".join(["'self'"] + (extra_connect_src or []))
    # F-18: 'unsafe-inline' removed from style-src in both SECURITY_HEADERS and here.
    return (
        f"default-src 'none'; "
        f"script-src {scripts}; "
        f"style-src 'self'; "
        f"img-src 'self' data:; "
        f"font-src 'self'; "
        f"connect-src {connect}; "
        f"frame-ancestors '{frames}'; "
        f"base-uri 'self'; "
        f"form-action 'self';"
    )
