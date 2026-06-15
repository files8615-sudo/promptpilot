"""
Extension & CLI Authentication — Phase 6
==========================================

Supports secure auth for:
  - VS Code extension   (SecretStorage API — short-lived tokens + rotation)
  - Chrome extension    (chrome.storage.session — ephemeral tokens)
  - CLI                 (device-code / browser-redirect PKCE flow)

SECURITY DESIGN:
  - All tokens are Supabase-issued (never custom-issued)
  - Access tokens: short-lived (1 hour default)
  - Refresh tokens: rotated on every use (Supabase handles this)
  - No long-lived tokens stored in extension storage
  - CLI device-code flow: user authenticates in browser; CLI receives token
    via local redirect on loopback (127.0.0.1:PORT)

Token storage guidance (enforced at the client level):
  VS Code:  vscode.SecretStorage API — OS keychain integration
  Chrome:   chrome.storage.session   — cleared on browser close
  CLI:      Platform keychain (keyring lib) or encrypted file at ~/.optim/auth.enc

Backend responsibilities:
  - POST /auth/device/code   — issue device code (CLI flow)
  - GET  /auth/device/poll   — poll for completion
  - POST /auth/token/refresh — Supabase refresh token rotation
  - POST /auth/token/revoke  — session termination
  - GET  /auth/status        — validate current token status
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Extension & CLI Auth"])

# ── Constants ─────────────────────────────────────────────────────────────────

DEVICE_CODE_TTL_SECONDS    = 300      # 5 min — device code validity
DEVICE_CODE_POLL_INTERVAL  = 5       # seconds between polls
ACCESS_TOKEN_TTL_SECONDS   = 3600    # 1 hour
CLI_LOOPBACK_PORTS         = [9876, 9877, 9878, 54321]  # loopback redirect candidates

_DEVICE_CODE_REDIS_PREFIX = "auth:device:"


def _device_redis():
    from shared_state import get_queue_redis_client
    return get_queue_redis_client()


async def _device_set(device_code: str, entry: Dict[str, Any], ttl: int) -> None:
    r = _device_redis()
    if r is None:
        raise HTTPException(503, "Device auth store unavailable")
    import json
    await r.setex(f"{_DEVICE_CODE_REDIS_PREFIX}{device_code}", ttl, json.dumps(entry))


async def _device_get(device_code: str) -> Optional[Dict[str, Any]]:
    r = _device_redis()
    if r is None:
        return None
    import json
    raw = await r.get(f"{_DEVICE_CODE_REDIS_PREFIX}{device_code}")
    if not raw:
        return None
    return json.loads(raw.decode() if isinstance(raw, bytes) else raw)


async def _device_delete(device_code: str) -> None:
    r = _device_redis()
    if r is not None:
        await r.delete(f"{_DEVICE_CODE_REDIS_PREFIX}{device_code}")


async def _device_find_by_user_code(user_code: str) -> Optional[str]:
    """Scan is avoided: user_code → device_code index key."""
    r = _device_redis()
    if r is None:
        return None
    raw = await r.get(f"{_DEVICE_CODE_REDIS_PREFIX}user:{user_code}")
    if not raw:
        return None
    return raw.decode() if isinstance(raw, bytes) else str(raw)


# ── Schemas ───────────────────────────────────────────────────────────────────

class DeviceCodeResponse(BaseModel):
    device_code:       str
    user_code:         str            # Short code shown to user: XXXX-XXXX
    verification_uri:  str            # URL user visits to authorize
    expires_in:        int
    interval:          int

class DevicePollResponse(BaseModel):
    status:            str            # pending | authorized | expired | denied
    access_token:      Optional[str]  = None
    refresh_token:     Optional[str]  = None
    expires_in:        Optional[int]  = None

class TokenRefreshRequest(BaseModel):
    refresh_token: str

class TokenRefreshResponse(BaseModel):
    access_token:  str
    refresh_token: str
    expires_in:    int
    token_type:    str = "Bearer"

class TokenRevokeRequest(BaseModel):
    refresh_token: Optional[str] = None
    session_id:    Optional[str] = None

class AuthStatusResponse(BaseModel):
    valid:        bool
    user_id:      Optional[str]  = None
    expires_at:   Optional[str]  = None
    auth_method:  Optional[str]  = None
    provider:     Optional[str]  = None


# ── Device Code Flow (CLI) ────────────────────────────────────────────────────

@router.post("/device/code", response_model=DeviceCodeResponse)
async def issue_device_code(request: Request) -> DeviceCodeResponse:
    """
    Step 1 of CLI auth: Issue a device code + user code.

    The CLI prints the user_code and verification_uri.
    The user visits the URI in a browser and enters the user_code.
    The CLI polls /auth/device/poll until authorized.

    PKCE-safe: the device_code is never shown to the user.
    The user_code is short and not secret — it's single-use with TTL.
    """
    device_code = secrets.token_urlsafe(32)
    user_code   = _generate_user_code()
    app_url     = os.getenv("APP_URL", "https://app.optimai.dev")
    expires_at  = time.time() + DEVICE_CODE_TTL_SECONDS

    entry = {
        "user_code":   user_code,
        "status":      "pending",
        "expires_at":  expires_at,
        "access_token": None,
        "refresh_token": None,
        "ip":          request.client.host if request.client else None,
    }
    await _device_set(device_code, entry, DEVICE_CODE_TTL_SECONDS)
    r = _device_redis()
    if r is not None:
        await r.setex(
            f"{_DEVICE_CODE_REDIS_PREFIX}user:{user_code}",
            DEVICE_CODE_TTL_SECONDS,
            device_code,
        )

    logger.info("device_code.issued user_code=%s ip=%s", user_code,
                request.client.host if request.client else "unknown")

    return DeviceCodeResponse(
        device_code      = device_code,
        user_code        = user_code,
        verification_uri = f"{app_url}/cli-auth?code={user_code}",
        expires_in       = DEVICE_CODE_TTL_SECONDS,
        interval         = DEVICE_CODE_POLL_INTERVAL,
    )


@router.get("/device/poll", response_model=DevicePollResponse)
async def poll_device_code(device_code: str, request: Request) -> DevicePollResponse:
    """
    Step 2 of CLI auth: Poll for device authorization completion.

    Returns:
      pending   — user has not yet authorized
      authorized — user authorized; access_token and refresh_token provided
      expired    — device code TTL exceeded; start over
      denied     — user explicitly denied the request
    """
    entry = await _device_get(device_code)
    if not entry:
        raise HTTPException(400, "Invalid device code")

    if time.time() > entry["expires_at"]:
        await _device_delete(device_code)
        return DevicePollResponse(status="expired")

    if entry["status"] == "pending":
        return DevicePollResponse(status="pending")

    if entry["status"] == "denied":
        await _device_delete(device_code)
        return DevicePollResponse(status="denied")

    if entry["status"] == "authorized":
        resp = DevicePollResponse(
            status        = "authorized",
            access_token  = entry["access_token"],
            refresh_token = entry["refresh_token"],
            expires_in    = ACCESS_TOKEN_TTL_SECONDS,
        )
        await _device_delete(device_code)   # single-use
        return resp

    return DevicePollResponse(status="pending")


@router.post("/device/authorize", include_in_schema=False)
async def authorize_device_code(user_code: str, request: Request) -> Dict[str, str]:
    """
    Called by the browser-based authorization page after the user authenticates
    with Supabase. Completes the device code flow by attaching the Supabase
    session tokens to the device code entry.

    This endpoint is browser-facing and protected by standard session auth.
    """
    auth = getattr(request.state, "auth", None)
    if not auth:
        raise HTTPException(401, "Authentication required")

    matched_key = await _device_find_by_user_code(user_code)
    if not matched_key:
        raise HTTPException(400, "Invalid or expired user code")

    entry = await _device_get(matched_key)
    if not entry or entry.get("status") != "pending":
        raise HTTPException(400, "Invalid or expired user code")

    entry["status"] = "authorized"
    ttl = max(1, int(entry["expires_at"] - time.time()))
    await _device_set(matched_key, entry, ttl)
    # access_token and refresh_token are set by the frontend JS after Supabase auth
    logger.info("device_code.authorized user_code=%s user_id=%s", user_code, auth.user_id)
    return {"status": "authorized"}


# ── Token Refresh ─────────────────────────────────────────────────────────────

@router.post("/token/refresh", response_model=TokenRefreshResponse)
async def refresh_token(body: TokenRefreshRequest, request: Request) -> TokenRefreshResponse:
    """
    Rotate a Supabase refresh token.
    Delegates to Supabase Auth REST API to perform token rotation.

    SECURITY:
      - The backend never stores refresh tokens
      - Every refresh rotation invalidates the previous refresh token
      - Rate-limited to prevent abuse (Supabase enforces server-side)
    """
    supabase_url = os.getenv("SUPABASE_URL", "")
    anon_key     = os.getenv("SUPABASE_ANON_KEY", "")

    if not supabase_url or not anon_key:
        raise HTTPException(503, "Auth service not configured")

    try:
        import httpx
        from services.security.ssrf_protection import SSRFSafeAsyncTransport

        async with httpx.AsyncClient(
            transport=SSRFSafeAsyncTransport(), timeout=10.0,
        ) as client:
            resp = await client.post(
                f"{supabase_url}/auth/v1/token?grant_type=refresh_token",
                headers={
                    "apikey":       anon_key,
                    "Content-Type": "application/json",
                },
                json={"refresh_token": body.refresh_token},
            )

        if resp.status_code == 400:
            raise HTTPException(401, "Invalid or expired refresh token")
        resp.raise_for_status()
        data = resp.json()

        return TokenRefreshResponse(
            access_token  = data["access_token"],
            refresh_token = data["refresh_token"],
            expires_in    = data.get("expires_in", ACCESS_TOKEN_TTL_SECONDS),
        )

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("token_refresh.error: %s", exc)
        raise HTTPException(503, "Token refresh failed")


# ── Token Revoke ──────────────────────────────────────────────────────────────

@router.post("/token/revoke", status_code=204, response_class=Response, response_model=None)
async def revoke_token(body: TokenRevokeRequest, request: Request) -> Response:
    """
    Revoke a session / refresh token via Supabase Admin API.
    Called when the user logs out of the VS Code extension, Chrome extension, or CLI.
    """
    supabase_url    = os.getenv("SUPABASE_URL", "")
    service_role_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")

    if not supabase_url or not service_role_key:
        return Response(status_code=204)  # Best-effort — log and continue

    try:
        import httpx
        from services.security.ssrf_protection import SSRFSafeAsyncTransport

        async with httpx.AsyncClient(
            transport=SSRFSafeAsyncTransport(), timeout=10.0,
        ) as client:
            if body.session_id:
                # Revoke specific session via admin API
                await client.delete(
                    f"{supabase_url}/auth/v1/admin/users/{body.session_id}/sessions",
                    headers={
                        "apikey":         service_role_key,
                        "Authorization":  f"Bearer {service_role_key}",
                    },
                )
            elif body.refresh_token:
                # Logout via public API
                await client.post(
                    f"{supabase_url}/auth/v1/logout",
                    headers={"apikey": os.getenv("SUPABASE_ANON_KEY", "")},
                    json={"refresh_token": body.refresh_token},
                )

        logger.info("token_revoke.success session_id=%s", body.session_id)

    except Exception as exc:
        logger.warning("token_revoke.error (non-fatal): %s", exc)

    return Response(status_code=204)


# ── Auth Status ───────────────────────────────────────────────────────────────

@router.get("/status", response_model=AuthStatusResponse)
async def auth_status(request: Request) -> AuthStatusResponse:
    """
    Validate current auth state. Called by extensions on startup to check
    whether stored credentials are still valid.

    Returns valid=False if no auth context is attached (middleware rejected).
    """
    auth = getattr(request.state, "auth", None)
    if not auth:
        return AuthStatusResponse(valid=False)

    expires_at_str = None
    if hasattr(auth, "expires_at") and auth.expires_at:
        try:
            expires_at_str = datetime.fromtimestamp(
                auth.expires_at, tz=timezone.utc
            ).isoformat()
        except Exception:
            pass

    return AuthStatusResponse(
        valid       = True,
        user_id     = auth.user_id,
        expires_at  = expires_at_str,
        auth_method = "api_key" if getattr(auth, "plan_code", "") == "api_key" else "jwt",
    )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _generate_user_code() -> str:
    """Generate a human-readable XXXX-XXXX device code."""
    chars = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # No I, O, 0, 1 (ambiguous)
    part1 = "".join(secrets.choice(chars) for _ in range(4))
    part2 = "".join(secrets.choice(chars) for _ in range(4))
    return f"{part1}-{part2}"


# ── VS Code Extension Auth Guide ──────────────────────────────────────────────
#
# VS Code extensions should follow this pattern:
#
#   1. Call supabase.auth.signInWithOAuth({ provider: 'google', options: {
#        redirectTo: vscode.env.uriHandler.asExternalUri(callbackUri),
#        flowType: 'pkce',
#      }})
#   2. Handle the callback in a UriHandler
#   3. Store access_token via context.secrets.store('auth.token', accessToken)
#   4. Store refresh_token via context.secrets.store('auth.refresh', refreshToken)
#   5. On API calls: Authorization: Bearer {access_token}
#   6. On 401: call /auth/token/refresh with refresh_token, update secrets store
#   7. On logout: call /auth/token/revoke, then context.secrets.delete(...)
#
# NEVER store tokens in context.globalState or workspace settings (not encrypted).
#
# ── Chrome Extension Auth Guide ───────────────────────────────────────────────
#
#   1. Use chrome.identity.launchWebAuthFlow with Supabase OAuth URL
#   2. Store access_token in chrome.storage.session (cleared on browser close)
#   3. Store refresh_token in chrome.storage.local with encryption
#      (use SubtleCrypto to encrypt with a key derived from the user's profile ID)
#   4. On 401: refresh via background service worker calling /auth/token/refresh
#   5. On logout: chrome.storage.session.clear() + chrome.storage.local.remove(...)
