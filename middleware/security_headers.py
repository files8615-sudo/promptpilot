"""
security_headers.py — DEPRECATED / NO-OP

Security headers are now injected exclusively by ZeroTrustMiddleware
(middleware/zero_trust_auth.py → _inject_headers → SECURITY_HEADERS dict).

This module is kept as a stub so existing imports do not break.
Do NOT re-add header injection here — having two middlewares set
Content-Security-Policy causes the last-registered one to silently
win, creating unpredictable CSP behaviour.

To change security headers, edit SECURITY_HEADERS in zero_trust_auth.py.
"""
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """No-op stub. Headers are set by ZeroTrustMiddleware."""

    async def dispatch(self, request: Request, call_next) -> Response:
        return await call_next(request)


def add_security_headers(app) -> None:
    """No-op stub. ZeroTrustMiddleware already handles all security headers."""
    pass
