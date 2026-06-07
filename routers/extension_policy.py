"""
routers/extension_policy.py — Remote Kill Switch Endpoint
==========================================================
Serves the extension runtime policy used by the browser extension's kill switch.
The extension polls this endpoint every 5 minutes to receive:
  - Feature-level disable flags
  - Provider disable list
  - Emergency kill_all flag
  - Active experiments configuration

This endpoint is:
  - Publicly accessible with optional auth (cached aggressively for unauthenticated callers)
  - Rate-limited to 1 req / 5 min per IP by Redis
  - Served from an in-memory cache with 5-minute TTL to avoid DB pressure

Response shape matches the extension's killSwitch.js expectations exactly.

GET /extension/runtime-policy
"""

import logging
import os
import time
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Request, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/extension", tags=["Extension Policy"])

# ── In-memory policy cache (5-minute TTL) ─────────────────────────────────────
_POLICY_CACHE: Dict[str, Any] = {}
_POLICY_CACHE_TTL = 300  # 5 minutes
_POLICY_CACHE_TS  = 0.0


def _get_cached_policy() -> Optional[Dict[str, Any]]:
    """Return cached policy if still fresh."""
    if time.monotonic() - _POLICY_CACHE_TS < _POLICY_CACHE_TTL:
        return _POLICY_CACHE.get("policy")
    return None


def _set_cached_policy(policy: Dict[str, Any]) -> None:
    global _POLICY_CACHE_TS
    _POLICY_CACHE["policy"] = policy
    _POLICY_CACHE_TS = time.monotonic()


# ── Policy Model ──────────────────────────────────────────────────────────────

class RuntimePolicy(BaseModel):
    kill_all:             bool       = False
    disabled_features:    List[str]  = []
    disabled_providers:   List[str]  = []
    disabled_experiments: List[str]  = []
    unsafe_endpoints:     List[str]  = []
    policy_version:       str        = "1.0"
    generated_at:         str        = ""
    ttl_seconds:          int        = 300


def _build_policy() -> Dict[str, Any]:
    """
    Build the current runtime policy from environment flags and service state.
    Falls back gracefully if any service is unavailable.
    """
    policy = RuntimePolicy(
        kill_all=False,
        disabled_features=[],
        disabled_providers=[],
        disabled_experiments=[],
        unsafe_endpoints=[],
        policy_version="1.0",
        generated_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        ttl_seconds=_POLICY_CACHE_TTL,
    )

    # ── Read kill_all from environment (ops can set this quickly) ─────────────
    if os.getenv("EXTENSION_KILL_ALL", "false").lower() in ("1", "true", "yes"):
        policy.kill_all = True
        logger.warning("[ExtensionPolicy] EXTENSION_KILL_ALL=true — broadcasting kill_all to all extensions")

    # ── Disabled features from environment ────────────────────────────────────
    # Format: EXTENSION_DISABLED_FEATURES=telemetry,swarm
    raw_features = os.getenv("EXTENSION_DISABLED_FEATURES", "")
    if raw_features:
        policy.disabled_features = [f.strip() for f in raw_features.split(",") if f.strip()]

    # ── Disabled providers ────────────────────────────────────────────────────
    # Format: EXTENSION_DISABLED_PROVIDERS=openai,anthropic
    raw_providers = os.getenv("EXTENSION_DISABLED_PROVIDERS", "")
    if raw_providers:
        policy.disabled_providers = [p.strip() for p in raw_providers.split(",") if p.strip()]

    # ── Try to read from provider health service (graceful degradation) ───────
    try:
        from services.provider_health import get_degraded_providers
        degraded = get_degraded_providers()
        if degraded:
            policy.disabled_providers = list(set(policy.disabled_providers + degraded))
    except Exception:
        pass  # Provider health service unavailable — use env-based list

    # ── Try to read feature flags from governance (graceful degradation) ──────
    try:
        from services.feature_flags import get_disabled_extension_features
        runtime_disabled = get_disabled_extension_features()
        if runtime_disabled:
            policy.disabled_features = list(set(policy.disabled_features + runtime_disabled))
    except Exception:
        pass  # Feature flag service unavailable — use env-based list

    return policy.model_dump()


# ── Endpoint ───────────────────────────────────────────────────────────────────

@router.get(
    "/runtime-policy",
    summary="Extension Runtime Policy",
    description=(
        "Returns the current runtime policy for browser extensions. "
        "Polled every 5 minutes by the extension kill switch. "
        "Cached server-side for 5 minutes."
    ),
    response_model=RuntimePolicy,
)
async def get_runtime_policy(request: Request):
    """
    Serve the extension runtime policy.

    - No auth required (extensions may not have a valid session when polling)
    - Served from a 5-minute in-memory cache to reduce backend pressure
    - Cache-Control header instructs CDN/proxy to cache for 4 minutes
    """
    # Serve from cache if fresh
    cached = _get_cached_policy()
    if cached:
        return JSONResponse(
            content=cached,
            headers={
                "Cache-Control": "public, max-age=240",
                "X-Policy-Source": "cache",
            },
        )

    # Build fresh policy
    try:
        policy = _build_policy()
        _set_cached_policy(policy)
        return JSONResponse(
            content=policy,
            headers={
                "Cache-Control": "public, max-age=240",
                "X-Policy-Source": "live",
            },
        )
    except Exception as exc:
        logger.error("[ExtensionPolicy] Failed to build policy: %s", exc)
        # Return a safe default — do NOT crash or return 500
        # (extension must not become non-functional because this endpoint fails)
        return JSONResponse(
            content=RuntimePolicy(
                kill_all=False,
                generated_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            ).model_dump(),
            headers={"Cache-Control": "no-store"},
        )
