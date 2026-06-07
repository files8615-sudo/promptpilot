"""
TLS/WSS Enforcement Middleware.

Enforces:
  1. HTTPS-only: HTTP requests redirected to HTTPS (configurable; disabled locally)
  2. Strict-Transport-Security (HSTS): max-age=31536000 + includeSubDomains + preload
  3. WebSocket upgrade must occur over WSS (wss://) in production
  4. Comprehensive security headers on every response
  5. Certificate pinning header (Expect-CT) for additional TLS enforcement

All settings are environment-driven so local dev can run without TLS.
"""
from __future__ import annotations

import logging
import os
from typing import Callable, Awaitable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response, RedirectResponse
from starlette.types import ASGIApp

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
_ENV = os.getenv("APP_ENV", "development").lower()
_IS_PROD = _ENV in ("production", "prod", "staging")

ENFORCE_HTTPS      = os.getenv("ENFORCE_HTTPS", "true" if _IS_PROD else "false").lower() not in ("0", "false", "no")
ENFORCE_WSS        = os.getenv("ENFORCE_WSS",  "true" if _IS_PROD else "false").lower() not in ("0", "false", "no")
HSTS_MAX_AGE       = int(os.getenv("HSTS_MAX_AGE", "31536000"))   # 1 year
HSTS_PRELOAD       = os.getenv("HSTS_PRELOAD", "true" if _IS_PROD else "false").lower() not in ("0", "false", "no")
SECURE_COOKIES     = os.getenv("SECURE_COOKIES", "true" if _IS_PROD else "false").lower() not in ("0", "false", "no")

# Paths that do not get HTTPS redirect (health-checks from internal load balancers)
_HTTPS_EXEMPT = {"/health", "/healthz", "/ping", "/metrics"}


class TLSEnforcementMiddleware(BaseHTTPMiddleware):
    """
    Middleware enforcing TLS, HSTS, and comprehensive security headers.

    Security headers applied:
      - Strict-Transport-Security (HSTS)
      - X-Content-Type-Options: nosniff
      - X-Frame-Options: DENY
      - X-XSS-Protection: 0  (modern browsers use CSP; old header is harmful)
      - Content-Security-Policy (strict, configurable)
      - Referrer-Policy: strict-origin-when-cross-origin
      - Permissions-Policy: restrictive defaults
      - Cross-Origin-Opener-Policy: same-origin
      - Cross-Origin-Resource-Policy: same-site
      - Expect-CT: enforce, max-age=86400
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # ── HTTPS redirect ────────────────────────────────────────────────
        if ENFORCE_HTTPS and request.url.path not in _HTTPS_EXEMPT:
            proto = request.headers.get("X-Forwarded-Proto", "").lower()
            scheme = proto or request.url.scheme
            if scheme == "http":
                https_url = str(request.url).replace("http://", "https://", 1)
                logger.info("tls_middleware: redirecting HTTP->HTTPS: %s", request.url.path)
                return RedirectResponse(
                    url=https_url,
                    status_code=301,
                    headers={"Strict-Transport-Security": self._hsts_header()},
                )

        # ── WSS enforcement for WebSocket upgrades ────────────────────────
        is_ws = request.headers.get("upgrade", "").lower() == "websocket"
        if ENFORCE_WSS and is_ws:
            proto = request.headers.get("X-Forwarded-Proto", "").lower()
            scheme = proto or request.url.scheme
            if scheme not in ("https", "wss"):
                logger.warning(
                    "tls_middleware: WebSocket upgrade over plain HTTP rejected path=%s",
                    request.url.path,
                )
                return Response(
                    content='{"detail":"WebSocket connections must use WSS in production"}',
                    status_code=400,
                    media_type="application/json",
                )

        response = await call_next(request)

        # ── Security headers ──────────────────────────────────────────────
        if _IS_PROD or ENFORCE_HTTPS:
            response.headers["Strict-Transport-Security"] = self._hsts_header()

        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "0"  # Disable old header; use CSP
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Cross-Origin-Resource-Policy"] = "same-site"
        response.headers["Permissions-Policy"] = (
            "geolocation=(), microphone=(), camera=(), payment=(), usb=(), "
            "magnetometer=(), gyroscope=(), speaker=(), fullscreen=(self)"
        )

        # CSP — strict but compatible with API responses + WebSocket
        csp = self._build_csp()
        response.headers["Content-Security-Policy"] = csp

        # Expect-CT (certificate transparency enforcement)
        if _IS_PROD:
            response.headers["Expect-CT"] = "enforce, max-age=86400"

        # Remove server identification headers (MutableHeaders has no pop)
        if "Server" in response.headers:
            try:
                del response.headers["Server"]
            except Exception:
                pass
        if "X-Powered-By" in response.headers:
            try:
                del response.headers["X-Powered-By"]
            except Exception:
                pass

        return response

    @staticmethod
    def _hsts_header() -> str:
        value = f"max-age={HSTS_MAX_AGE}; includeSubDomains"
        if HSTS_PRELOAD:
            value += "; preload"
        return value

    @staticmethod
    def _build_csp() -> str:
        """
        Build a strict Content-Security-Policy.
        Customise WS_ORIGINS env var for your WebSocket server addresses.
        """
        ws_origins = os.getenv("CSP_WS_ORIGINS", "wss://api.example.com")
        api_origins = os.getenv("CSP_API_ORIGINS", "https://api.example.com")

        return (
            f"default-src 'none'; "
            f"script-src 'self'; "
            f"style-src 'self' 'unsafe-inline'; "  # Allow inline styles for UI
            f"img-src 'self' data: https:; "
            f"font-src 'self'; "
            f"connect-src 'self' {api_origins} {ws_origins}; "
            f"frame-ancestors 'none'; "
            f"form-action 'self'; "
            f"base-uri 'self'; "
            f"upgrade-insecure-requests;"
        )
