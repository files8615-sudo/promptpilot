import secrets
from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

class BrowserSecurityMiddleware(BaseHTTPMiddleware):
    """
    Enterprise Browser Security Hardening
    Implements strict CSP with connect-src streaming restrictions,
    HSTS, COOP, COEP, Trusted Types, and CSP violation reporting.
    """
    async def dispatch(self, request: Request, call_next) -> Response:
        # Generate strict nonce for CSP
        nonce = secrets.token_urlsafe(32)
        request.state.csp_nonce = nonce

        response = await call_next(request)

        # Content Security Policy (Strict with connect-src and report-uri)
        csp = (
            f"default-src 'self'; "
            f"script-src 'self' 'nonce-{nonce}' 'strict-dynamic'; "
            f"style-src 'self' 'nonce-{nonce}'; "
            f"object-src 'none'; "
            f"base-uri 'none'; "
            f"form-action 'self'; "
            f"frame-ancestors 'none'; "
            f"connect-src 'self' https://*.openai.com https://*.groq.com; "
            f"report-uri /api/security/csp-report; "
            f"require-trusted-types-for 'script';"
        )
        
        response.headers["Content-Security-Policy"] = csp
        
        # HSTS - Strict Transport Security
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains; preload"
        
        # X-Frame-Options (Legacy mitigation, mostly handled by CSP frame-ancestors)
        response.headers["X-Frame-Options"] = "DENY"
        
        # X-Content-Type-Options
        response.headers["X-Content-Type-Options"] = "nosniff"
        
        # Referrer Policy
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        
        # Permissions Policy
        response.headers["Permissions-Policy"] = (
            "geolocation=(), microphone=(), camera=(), payment=(), usb=(), "
            "magnetometer=(), gyroscope=(), sync-xhr=()"
        )

        # Cross-Origin Isolation (COOP / COEP)
        response.headers["Cross-Origin-Embedder-Policy"] = "require-corp"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        
        return response
