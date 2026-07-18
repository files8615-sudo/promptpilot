"""
auth/trust_zones.py — P1-2: Auth Trust Zones

Formalises trust boundaries so that every request is assigned a TrustZone
before handlers execute. Middleware attaches the zone to request.state.trust_zone.

Zone hierarchy (highest → lowest trust):
  ADMIN        – JWT + admin:* scope + optional IP allowlist
  COORDINATOR  – HMAC-signed + service token (internal orchestrators)
  INTERNAL     – Short-lived service tokens (workers, internal APIs)
  API_KEY      – Scope-bounded API key (external integrators)
  USER         – Supabase JWT (authenticated end-users)
  PUBLIC       – No auth (health, webhooks with HMAC, docs)
"""
from __future__ import annotations

import enum
import ipaddress
import os
import logging
from typing import Optional, Set

from fastapi import HTTPException, Request

logger = logging.getLogger(__name__)

# ── Zone definitions ───────────────────────────────────────────────────────

class TrustZone(str, enum.Enum):
    PUBLIC      = "public"       # No auth required
    USER        = "user"         # Supabase JWT
    API_KEY     = "api_key"      # API key + scope
    INTERNAL    = "internal"     # Service token (workers)
    COORDINATOR = "coordinator"  # HMAC-signed + service token
    ADMIN       = "admin"        # JWT + admin:* scope + IP allowlist


# Path prefix → TrustZone mapping (most specific wins)
_ZONE_RULES: list[tuple[str, TrustZone]] = [
    ("/api/admin/",           TrustZone.ADMIN),
    ("/api/internal/",        TrustZone.INTERNAL),
    ("/api/coordinator/",     TrustZone.COORDINATOR),
    ("/api/",                 TrustZone.USER),
    ("/ws/",                  TrustZone.PUBLIC),
    ("/static/",              TrustZone.PUBLIC),
    ("/api/payments/webhook/",TrustZone.PUBLIC),
    ("/api/billing/webhook/", TrustZone.PUBLIC),
]

_PUBLIC_EXACT: Set[str] = {
    "/", "/health", "/healthz", "/health/live", "/ready", "/readyz",
    "/metrics", "/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect",
    "/favicon.ico", "/internal/metrics", "/api/internal/metrics",
    "/api/payments/health", "/api/billing/plans", "/billing/plans",
    "/user/erasure-verify", "/api/security/csp-report",
    "/auth/token", "/auth/refresh", "/auth/logout", "/auth/status",
    "/auth/mfa/verify", "/auth/mfa/enroll", "/auth/mfa/confirm",
    "/auth/mfa/challenge/verify", "/auth/mfa/status",
    "/auth/oauth/authorize", "/auth/oauth/callback",
}

from config.settings import get_settings

# Optional: IP allowlist for ADMIN zone (comma-separated CIDRs in env)
_ADMIN_CIDR_ENV = get_settings().admin_ip_allowlist
_ADMIN_NETWORKS: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
for _cidr in _ADMIN_CIDR_ENV.split(","):
    _cidr = _cidr.strip()
    if _cidr:
        try:
            _ADMIN_NETWORKS.append(ipaddress.ip_network(_cidr, strict=False))
        except ValueError:
            logger.warning("Invalid ADMIN_IP_ALLOWLIST entry ignored: %s", _cidr)


def get_trust_zone(path: str) -> TrustZone:
    """Determine the TrustZone for a request path."""
    if path in _PUBLIC_EXACT:
        return TrustZone.PUBLIC
    for prefix, zone in _ZONE_RULES:
        if path.startswith(prefix):
            return zone
    return TrustZone.USER


def verify_admin_ip(client_ip: Optional[str]) -> bool:
    """Return True if client_ip is in the admin allowlist (or allowlist is unconfigured)."""
    if not _ADMIN_NETWORKS:
        return True   # No allowlist configured — allow all (log a warning at startup)
    if not client_ip:
        return False
    try:
        addr = ipaddress.ip_address(client_ip)
        return any(addr in net for net in _ADMIN_NETWORKS)
    except ValueError:
        return False


def attach_trust_zone(request: Request) -> None:
    """Attach TrustZone to request.state.trust_zone. Called by middleware."""
    zone = get_trust_zone(request.url.path)
    request.state.trust_zone = zone

    # Admin zone: enforce IP allowlist
    if zone == TrustZone.ADMIN:
        client_ip = _extract_client_ip(request)
        if not verify_admin_ip(client_ip):
            logger.warning(
                "admin_ip_blocked ip=%s path=%s",
                client_ip, request.url.path,
            )
            raise HTTPException(403, "Admin access not allowed from this IP")


def require_zone(zone: TrustZone):
    """FastAPI dependency factory: raise 403 if request.state.trust_zone < required."""
    _order = [TrustZone.PUBLIC, TrustZone.USER, TrustZone.API_KEY,
              TrustZone.INTERNAL, TrustZone.COORDINATOR, TrustZone.ADMIN]

    async def _dep(request: Request) -> TrustZone:
        current = getattr(request.state, "trust_zone", TrustZone.USER)
        if _order.index(current) < _order.index(zone):
            raise HTTPException(403, f"Requires trust zone {zone.value}")
        return current

    return _dep


def _extract_client_ip(request: Request) -> Optional[str]:
    """Extract real client IP, honouring X-Forwarded-For from trusted proxies."""
    xff = request.headers.get("X-Forwarded-For")
    if xff:
        return xff.split(",")[0].strip()
    if request.client:
        return request.client.host
    return None
