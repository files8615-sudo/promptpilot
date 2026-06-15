"""
Auth Router v3.0 -- OAuth2/OIDC + PKCE + MFA

New endpoints added (backwards-compatible with existing /auth/token, /refresh, /logout, /status):

  GET  /auth/oauth/authorize        -- initiate PKCE authorization flow
  GET  /auth/oauth/callback         -- PKCE callback handler (code exchange)
  POST /auth/mfa/enroll             -- begin TOTP enrollment (returns secret + QR URI)
  POST /auth/mfa/confirm            -- confirm enrollment (verifies first TOTP code)
  POST /auth/mfa/verify             -- verify TOTP/backup code (elevates session)
  DELETE /auth/mfa                  -- revoke MFA (admin or self)
  GET  /auth/mfa/status             -- check if user has MFA enrolled
  POST /auth/secrets/rotate         -- rotate SECRET_KEY (admin)
  POST /auth/secrets/rotate-api-key -- rotate tenant API key (admin)

Security posture v3:
  - Access tokens: RS256-signed, 15-min, nonce-bound (Redis)
  - Refresh tokens: HttpOnly + Secure + SameSite=Strict, bound to /auth path
  - Sessions: server-side (Redis), absolute + idle TTL, fingerprint-bound
  - MFA: TOTP (RFC 6238), replay-protected, rate-limited, Fernet-encrypted secrets
  - PKCE: S256 challenge, state/nonce in Redis (not browser), code tombstoning
  - Secrets: RSA-2048 keys (or HS256 grace fallback), rotation with 15-min overlap
  - Cookies: __Secure- prefix, SameSite=Strict, HttpOnly, Secure
"""
from __future__ import annotations

import logging
import os
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response, Depends
from pydantic import BaseModel, Field

from services.secure_token_store import (
    SecureTokenStore,
    get_secure_token_store,
    request_fingerprint,
    REDIS_NS_REFRESH,
)
from services.session_manager import (
    get_session_manager,
    session_fingerprint,
    SESSION_COOKIE_NAME,
)
from services.mfa_service import get_mfa_service
from services.oauth2_pkce import PKCESessionStore
from services.secret_rotation import get_secret_rotation_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Auth"])

_HTTPS_ONLY = os.getenv("SECURE_COOKIES", "true").lower() not in ("0", "false", "no")
_OIDC_PROVIDER_URL = os.getenv("OIDC_PROVIDER_URL", "")   # e.g. https://accounts.google.com

# AUTH-05 RESIDUAL FIX: Validate APP_URL/FRONTEND_URL against ALLOWED_REDIRECT_URIS.
# The OAuth callback redirects to APP_URL. If APP_URL is misconfigured (e.g., points
# to an attacker domain), the authorization code is forwarded to an attacker.
# Validate at import time so the server refuses to start with a dangerous config.
_APP_URL = os.getenv("APP_URL", os.getenv("FRONTEND_URL", "http://localhost:5173")).rstrip("/")
_ALLOWED_REDIRECT_URIS: list[str] = [
    u.strip() for u in os.getenv("ALLOWED_REDIRECT_URIS", "http://localhost").split(",") if u.strip()
]
_DEPLOY_ENV_AUTH = os.getenv("DEPLOY_ENV", "development").lower()

def _validate_app_url_against_allowed_uris() -> None:
    """Fail startup if APP_URL domain is not covered by ALLOWED_REDIRECT_URIS."""
    from urllib.parse import urlparse
    app_parsed = urlparse(_APP_URL)
    app_host = app_parsed.hostname or ""
    if _DEPLOY_ENV_AUTH == "production":
        covered = any(
            urlparse(u).hostname == app_host
            for u in _ALLOWED_REDIRECT_URIS
        )
        if not covered:
            raise RuntimeError(
                f"AUTH-05 SECURITY: APP_URL hostname '{app_host}' is not represented in "
                f"ALLOWED_REDIRECT_URIS={_ALLOWED_REDIRECT_URIS!r}. "
                "OAuth callbacks could redirect to an unvalidated domain. "
                "Add a URI matching this hostname to ALLOWED_REDIRECT_URIS."
            )

_validate_app_url_against_allowed_uris()


# ── Models ─────────────────────────────────────────────────────

class SupabaseTokenRequest(BaseModel):
    supabase_access_token: str


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user_id: str


class MFAEnrollResponse(BaseModel):
    secret: str
    provisioning_uri: str
    message: str = "Scan the provisioning_uri as a QR code in your authenticator app"


class MFAVerifyRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=16)


class MFAConfirmRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=6)


class OAuthAuthorizeRequest(BaseModel):
    redirect_uri: str
    code_challenge: str
    code_challenge_method: str = "S256"
    scopes: list[str] = Field(default_factory=lambda: ["openid", "profile", "email"])


class OAuthTokenExchangeRequest(BaseModel):
    state: str
    code_verifier: str
    # AUTH-02: `code` is no longer sent by the client — it is retrieved
    # server-side from pkce:pending:{state}.  Accept it as Optional for
    # backwards compatibility with older SPA builds during rollout.
    code: Optional[str] = None


class ExtensionRefreshRequest(BaseModel):
    refresh_token: str


# ── Helpers ────────────────────────────────────────────────────

def _get_pkce_store(request: Request) -> PKCESessionStore:
    from services.redis_client_wrapper import get_redis_wrapper
    w = get_redis_wrapper()
    r = w.get_raw_client()
    if r is None:
        raise HTTPException(503, "Auth service temporarily unavailable")
    return PKCESessionStore(r)


def _current_user_id_from_session(request: Request) -> Optional[str]:
    """Extract user_id from the session cookie (for authenticated endpoints)."""
    sid = request.cookies.get(SESSION_COOKIE_NAME)
    if not sid:
        return None
    # We can't await here in a sync context; callers that need this must be async
    return sid   # Returns the SID; callers must call session_manager.load()


# ── Legacy / Base endpoints (kept for backwards compat) ────────

@router.post("/token", response_model=AccessTokenResponse)
async def issue_token(
    body: SupabaseTokenRequest,
    request: Request,
    response: Response,
):
    """
    Exchange a valid Supabase JWT for a short-lived (15-min) internal access token.
    Creates a server-side session. Sets HttpOnly session cookie.

    Security upgrade v3: also creates a SessionManager entry. The refresh token
    cookie is still issued for backwards compat with existing extension clients.
    """
    from services.security.auth_backoff import get_auth_backoff_service
    import hashlib
    
    backoff_svc = get_auth_backoff_service()
    token_hash = hashlib.sha256(body.supabase_access_token.encode()).hexdigest()[:16]
    
    # Enforce exponential lockout backoff FIRST before any external resource queries
    await backoff_svc.check_backoff(request, identifier=token_hash)

    from services.distributed_rate_limiter import get_rate_limiter
    await get_rate_limiter().check(request, scope="auth_token")

    store = get_secure_token_store()
    sess_mgr = get_session_manager()

    origin = request.headers.get("origin")
    store.assert_allowed_origin(origin)

    from auth import verify_token
    payload = await verify_token(body.supabase_access_token)
    if payload is None:
        await backoff_svc.record_failure(request, identifier=token_hash)
        raise HTTPException(status_code=401, detail="Invalid or expired Supabase token")

    # Clear lockout counters on success
    await backoff_svc.record_success(request, identifier=token_hash)

    user_id = str(payload.get("sub", ""))
    if not user_id:
        raise HTTPException(status_code=401, detail="Token missing subject claim")

    roles: list[str] = []
    app_meta = payload.get("app_metadata") or {}
    if isinstance(app_meta.get("roles"), list):
        roles = [str(r) for r in app_meta["roles"]]

    fp = request_fingerprint(request)

    # AUTH-03 FIX: Create the server-side session FIRST so we have a session_id
    # to bind into the refresh token at issuance time.  This avoids the previous
    # two-step (issue unbound → revoke → reissue bound) pattern that created a
    # brief window with a dangling un-bound refresh token.
    mfa_enrolled = await get_mfa_service().is_enrolled(user_id)
    sess = await sess_mgr.create(
        user_id=user_id,
        fingerprint=session_fingerprint(request),
        roles=roles,
        mfa_verified=not mfa_enrolled,
    )

    try:
        tokens = await store.issue(
            user_id=user_id,
            fingerprint=fp,
            roles=roles,
            session_id=sess.session_id,  # AUTH-03: bind to session cookie
        )
    except RuntimeError as exc:
        logger.error("auth/token: issue failed: %s", exc)
        raise HTTPException(503, "Token service temporarily unavailable. Please retry.", headers={"Retry-After": "10"})

    # Set both refresh token cookie + session cookie
    cookie_kwargs = store.refresh_cookie_kwargs(secure=_HTTPS_ONLY)
    response.set_cookie(value=tokens.refresh_token, **cookie_kwargs)

    sess_kwargs = sess_mgr.cookie_kwargs(secure=_HTTPS_ONLY)
    response.set_cookie(value=sess.session_id, **sess_kwargs)

    # Set MFA-required header if enrolled
    if mfa_enrolled and not sess.mfa_verified:
        response.headers["X-MFA-Required"] = "true"

    return AccessTokenResponse(
        access_token=tokens.access_token,
        expires_in=tokens.access_expires_in,
        user_id=user_id,
    )


@router.post("/refresh", response_model=AccessTokenResponse)
async def refresh_token(request: Request, response: Response):
    """Rotate refresh token. Burns old token (one-time-use). Detects reuse."""
    from services.distributed_rate_limiter import get_rate_limiter
    await get_rate_limiter().check(request, scope="auth_refresh")

    store = get_secure_token_store()
    origin = request.headers.get("origin")
    store.assert_allowed_origin(origin)

    refresh_val = request.cookies.get("refresh_token")
    if not refresh_val:
        raise HTTPException(status_code=401, detail="Missing refresh token cookie")

    # AUTH-03 FIX: Extract session ID from HttpOnly session cookie.
    # Pass it to store.refresh() so it can validate the session binding.
    # If the cookie is missing, the binding check in SecureTokenStore will
    # reject the rotation when the token has a stored sid_hash.
    sid = request.cookies.get(SESSION_COOKIE_NAME)
    fp = request_fingerprint(request)
    try:
        tokens = await store.refresh(refresh_token=refresh_val, fingerprint=fp, session_id=sid)
    except ValueError as exc:
        err = str(exc).lower()
        if "reuse" in err:
            logger.error("auth/refresh: token reuse detected")
        elif "binding" in err or "session" in err:
            logger.warning("auth/refresh: session binding violation — %s", exc)
        # Deliberately opaque to the caller
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")
    except RuntimeError as exc:
        logger.error("auth/refresh: %s", exc)
        raise HTTPException(503, "Token service temporarily unavailable. Please retry.", headers={"Retry-After": "10"})

    payload = store._verify(tokens.access_token)
    user_id = str((payload or {}).get("sub", ""))

    cookie_kwargs = store.refresh_cookie_kwargs(secure=_HTTPS_ONLY)
    response.set_cookie(value=tokens.refresh_token, **cookie_kwargs)

    return AccessTokenResponse(
        access_token=tokens.access_token,
        expires_in=tokens.access_expires_in,
        user_id=user_id,
    )


@router.post("/logout", status_code=204, response_class=Response)
async def logout(request: Request, response: Response):
    """Revoke all tokens and sessions. Global logout across all clients."""
    store = get_secure_token_store()
    sess_mgr = get_session_manager()
    refresh_val = request.cookies.get("refresh_token")
    sid = request.cookies.get(SESSION_COOKIE_NAME)
    user_id: str | None = None

    if refresh_val:
        r = store._get_redis()
        if r is not None:
            data = await r.hgetall(f"{REDIS_NS_REFRESH}{refresh_val}")
            if data:
                uid_raw = data.get(b"user_id") or data.get("user_id", b"")
                user_id = uid_raw.decode() if isinstance(uid_raw, bytes) else str(uid_raw or "")
        if user_id:
            await store.revoke_all(user_id)
        else:
            await store.revoke(refresh_val)

    # Revoke server-side sessions
    if not user_id and sid:
        raw_sess = await sess_mgr._r.get(f"sess:{sid}")
        if raw_sess:
            import json
            d = json.loads(raw_sess)
            user_id = d.get("user_id")

    if user_id:
        await sess_mgr.revoke_all(user_id)
    elif sid:
        await sess_mgr.revoke(sid, "")

    # Also check Bearer token
    if not user_id:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            raw_jwt = auth_header.split(None, 1)[1]
            claims = store._verify(raw_jwt)
            if claims:
                user_id = str(claims.get("sub", ""))

    if user_id:
        try:
            from services.event_bus import publish_event
            await publish_event(
                event_type="user.session.revoked",
                tenant_id=user_id,
                payload={"reason": "user_logout", "revoked_at": __import__("time").time()},
                user_id=user_id,
            )
        except Exception as exc:
            logger.warning("auth/logout: failed to publish revocation event: %s", exc)

    # Clear all auth cookies
    for cookie_name, path in [("refresh_token", "/auth"), (SESSION_COOKIE_NAME, "/")]:
        response.delete_cookie(
            key=cookie_name, path=path,
            secure=_HTTPS_ONLY, httponly=True, samesite="strict",
        )


class ChallengeVerifyRequest(BaseModel):
    challenge_id: str
    code: str


@router.post("/mfa/challenge/verify")
async def verify_challenge_endpoint(body: ChallengeVerifyRequest):
    """Verify transient OTP step-up challenge to clear anomaly flag."""
    from services.security.challenge_registry import get_challenge_registry
    registry = get_challenge_registry()
    ok = registry.verify_challenge(body.challenge_id, body.code)
    if not ok:
        raise HTTPException(status_code=400, detail="Invalid or expired security step-up verification code")
    return {"status": "ok", "message": "Verification successful. Access restored."}


@router.get("/status")
async def token_status(request: Request):
    """Validate current access token + session. Returns 200 with claims or 401."""
    store = get_secure_token_store()
    sess_mgr = get_session_manager()

    auth = request.headers.get("Authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Authorization header")

    raw_jwt = auth.split(None, 1)[1]
    claims = await store.validate_access_token(raw_jwt)
    if not claims:
        raise HTTPException(status_code=401, detail="Invalid or expired access token")

    user_id = str(claims.get("sub", ""))
    
    # Check ChallengeRegistry for step-up challenge flag!
    from services.security.challenge_registry import get_challenge_registry
    registry = get_challenge_registry()
    if registry.is_step_up_required(user_id):
        challenge_id = registry.create_challenge(user_id, scope="impossible_travel")
        raise HTTPException(
            status_code=403,
            detail={
                "error": "challenge_required",
                "challenge_id": challenge_id,
                "message": "Security step-up verification required due to anomalous activity."
            }
        )

    # Check session for MFA state
    sid = request.cookies.get(SESSION_COOKIE_NAME)
    mfa_verified = True   # Default if no session found (legacy clients)
    if sid:
        fp = session_fingerprint(request)
        sess = await sess_mgr.load(sid, fp)
        if sess:
            mfa_verified = sess.mfa_verified

    return {
        "valid": True,
        "user_id": claims.get("sub"),
        "expires_in": max(0, int(claims.get("exp", 0)) - __import__("time").time()),
        "roles": claims.get("roles", []),
        "mfa_verified": mfa_verified,
    }


# ── OAuth2/PKCE endpoints ──────────────────────────────────────

@router.post("/oauth/authorize")
async def oauth_authorize(body: OAuthAuthorizeRequest, request: Request, response: Response):
    """
    Initiate PKCE OAuth2/OIDC authorization flow (public client).

    The browser/SPA generates code_verifier locally and sends only code_challenge.
    After IdP redirect, the client exchanges code + code_verifier via POST /oauth/token.
    """
    # AUTH-05 FIX: redirect_uri must be an exact match against the pre-registered
    # allowlist. Removed the localhost bypass — localhost is only allowed if
    # explicitly listed in ALLOWED_REDIRECT_URIS.
    if body.redirect_uri not in _ALLOWED_REDIRECT_URIS:
        raise HTTPException(400, "Invalid redirect_uri. Must be a pre-registered allowed URI.")


    store = _get_pkce_store(request)
    try:
        result = await store.begin_authorization_with_client_challenge(
            redirect_uri=body.redirect_uri,
            code_challenge=body.code_challenge,
            scopes=body.scopes,
            code_challenge_method=body.code_challenge_method,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # The state is already persisted server-side in Redis.
    # Return it in a short-lived cookie (10 min) for CSRF verification on callback.
    response.set_cookie(
        key="oauth_state",
        value=result["state"],
        httponly=True,
        secure=_HTTPS_ONLY,
        samesite="lax",   # Must be lax for OAuth redirect flows
        max_age=600,
        path="/auth/oauth",
    )

    # Build full authorization URL
    from urllib.parse import urlencode
    provider_url = _OIDC_PROVIDER_URL or "https://accounts.supabase.com"
    auth_url = f"{provider_url}/authorize?{urlencode(result['authorization_params'])}"

    return {
        "authorization_url": auth_url,
        "state": result["state"],
        "message": "Redirect the user to authorization_url",
    }


@router.get("/oauth/callback")
async def oauth_callback(
    request: Request,
    response: Response,
    code: str = "",
    state: str = "",
    error: Optional[str] = None,
):
    """
    IdP redirect handler - validates CSRF state, forwards code to SPA (no server verifier).

    Tokens are issued only via POST /oauth/token with the client-held code_verifier.
    """
    from fastapi.responses import RedirectResponse
    from urllib.parse import urlencode

    # AUTH-05 FIX: Use the module-level _APP_URL which has been validated against
    # ALLOWED_REDIRECT_URIS at startup — prevents open-redirect via misconfigured env var.
    app_base = _APP_URL

    if error:
        return RedirectResponse(f"{app_base}/auth/callback?{urlencode({'error': error})}")

    if not code or not state:
        raise HTTPException(400, "Missing code or state parameter")

    import secrets
    cookie_state = request.cookies.get("oauth_state")
    if not cookie_state or not secrets.compare_digest(cookie_state, state):
        logger.warning("auth/oauth/callback: state mismatch cookie=%s param=%s", cookie_state, state[:8])
        raise HTTPException(400, "OAuth2 state validation failed (CSRF protection)")

    from services.oauth2_pkce import PKCE_STATE_TTL_SEC

    pkce_store = _get_pkce_store(request)
    import json
    raw = await pkce_store._r.get(f"pkce:state:{state}")
    if not raw:
        raise HTTPException(400, "OAuth state expired or already used")

    state_record = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
    if "code_verifier" in state_record:
        raise HTTPException(400, "Legacy server-side PKCE session - restart login from the app")

    # Bind authorization code to state (single-use at token exchange)
    pending_key = f"pkce:pending:{state}"
    await pkce_store._r.setex(
        pending_key,
        PKCE_STATE_TTL_SEC,
        json.dumps({"code": code, "redirect_uri": state_record["redirect_uri"]}),
    )

    # AUTH-02 FIX: Do NOT forward `code` in the redirect URL.
    # The authorization code has been stored server-side in pkce:pending:{state}.
    # The SPA sends only `state` to POST /oauth/token; the server retrieves
    # the code from Redis internally.  This prevents code exposure in:
    #   - Browser address bar / history
    #   - Referer headers from sub-resources on /auth/callback
    #   - nginx/CDN/analytics access logs
    response = RedirectResponse(
        url=f"{app_base}/auth/callback?{urlencode({'state': state})}",
        status_code=302,
    )
    response.delete_cookie("oauth_state", path="/auth/oauth")
    return response


@router.post("/oauth/token", response_model=AccessTokenResponse)
async def oauth_token_exchange(
    body: OAuthTokenExchangeRequest,
    request: Request,
    response: Response,
):
    """
    Complete RFC 7636 PKCE: client sends authorization code + code_verifier over HTTPS.
    """
    from services.distributed_rate_limiter import get_rate_limiter
    await get_rate_limiter().check(request, scope="auth_oauth_token")

    pkce_store = _get_pkce_store(request)
    import json

    pending_key = f"pkce:pending:{body.state}"
    raw_pending = await pkce_store._r.get(pending_key)
    if not raw_pending:
        raise HTTPException(400, "OAuth state expired or already used")

    pending = json.loads(raw_pending.decode() if isinstance(raw_pending, bytes) else raw_pending)
    # AUTH-02 FIX: Retrieve code exclusively from server-side Redis.
    # The client no longer sends the code (see oauth_callback fix).
    # If client sends code for backward-compat, ignore it — we use the
    # server-stored value only, preventing log/history exposure.
    server_code = pending.get("code")
    if not server_code:
        raise HTTPException(400, "No authorization code found for this state")

    try:
        record = await pkce_store.complete_authorization(
            state=body.state,
            received_code=server_code,
            code_verifier=body.code_verifier,
        )
    except ValueError as exc:
        logger.error("auth/oauth/token: %s", exc)
        raise HTTPException(400, str(exc)) from exc
    finally:
        await pkce_store._r.delete(pending_key)

    token_response = await _exchange_code_with_provider(
        code=server_code,
        redirect_uri=record["redirect_uri"],
        code_verifier=body.code_verifier,
    )
    if not token_response:
        raise HTTPException(502, "Failed to exchange authorization code with provider")

    user_id = token_response.get("user_id") or token_response.get("sub")
    roles = token_response.get("roles", [])
    if not user_id:
        raise HTTPException(401, "Provider returned no user identity")

    store = get_secure_token_store()
    sess_mgr = get_session_manager()
    fp = request_fingerprint(request)

    # AUTH-03 FIX: Session-bound token for the OAuth/PKCE browser flow.
    # Create session first (same pattern as /token) so we have a session_id
    # to bind into the refresh token at issuance — no dangling unbound token.
    mfa_enrolled = await get_mfa_service().is_enrolled(str(user_id))
    sess = await sess_mgr.create(
        user_id=str(user_id),
        fingerprint=session_fingerprint(request),
        roles=roles,
        mfa_verified=not mfa_enrolled,
    )

    try:
        tokens = await store.issue(
            user_id=str(user_id),
            fingerprint=fp,
            roles=roles,
            session_id=sess.session_id,  # AUTH-03: bind refresh token to session
        )
    except RuntimeError as exc:
        logger.error("auth/oauth/token: issue failed: %s", exc)
        raise HTTPException(503, "Token service temporarily unavailable. Please retry.", headers={"Retry-After": "10"})

    cookie_kwargs = store.refresh_cookie_kwargs(secure=_HTTPS_ONLY)
    response.set_cookie(value=tokens.refresh_token, **cookie_kwargs)

    # Set session cookie so the browser can present it on /auth/refresh
    sess_kwargs = sess_mgr.cookie_kwargs(secure=_HTTPS_ONLY)
    response.set_cookie(value=sess.session_id, **sess_kwargs)

    if mfa_enrolled and not sess.mfa_verified:
        response.headers["X-MFA-Required"] = "true"

    return AccessTokenResponse(
        access_token=tokens.access_token,
        expires_in=tokens.access_expires_in,
        user_id=str(user_id),
    )


async def _exchange_code_with_provider(code: str, redirect_uri: str, code_verifier: str) -> Optional[dict]:
    """Exchange auth code with OIDC provider. Returns normalized token dict."""
    provider_url = _OIDC_PROVIDER_URL
    if not provider_url:
        # Supabase handles this differently - use their token endpoint
        supabase_url = os.getenv("SUPABASE_URL", "")
        if supabase_url:
            provider_url = supabase_url
        else:
            logger.warning("auth: no OIDC_PROVIDER_URL configured, cannot exchange code")
            return None

    try:
        import httpx
        from services.security.ssrf_protection import SSRFSafeAsyncTransport
        token_endpoint = f"{provider_url}/auth/v1/token?grant_type=pkce"
        anon_key = os.getenv("SUPABASE_ANON_KEY", "")
        headers = {"apikey": anon_key, "Content-Type": "application/json"} if anon_key else {}

        async with httpx.AsyncClient(transport=SSRFSafeAsyncTransport(), timeout=10.0) as client:
            resp = await client.post(token_endpoint, json={
                "auth_code": code,
                "code_verifier": code_verifier,
                "redirect_uri": redirect_uri,
            }, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        # Normalize response
        user = data.get("user") or {}
        return {
            "user_id": user.get("id") or data.get("user_id"),
            "sub": user.get("id"),
            "roles": [],
            "access_token": data.get("access_token"),
        }
    except Exception as exc:
        logger.error("auth: code exchange failed: %s", exc)
        return None


# ── MFA endpoints ──────────────────────────────────────────────

@router.post("/mfa/enroll", response_model=MFAEnrollResponse)
async def mfa_enroll(request: Request):
    """
    Begin TOTP MFA enrollment.

    Requires: valid Bearer access token or session cookie.
    Returns: TOTP secret + otpauth:// URI for QR code.
    Call /auth/mfa/confirm with a valid code to activate.
    """
    user_id, email = await _require_authenticated_user(request)

    mfa = get_mfa_service()
    result = await mfa.enroll(user_id=user_id, email=email or user_id)

    return MFAEnrollResponse(
        secret=result["secret"],
        provisioning_uri=result["provisioning_uri"],
    )


@router.post("/mfa/confirm")
async def mfa_confirm(body: MFAConfirmRequest, request: Request):
    """
    Confirm MFA enrollment by verifying the first TOTP code.
    Returns 10 backup codes (shown once - user must store these).
    """
    user_id, _ = await _require_authenticated_user(request)
    mfa = get_mfa_service()

    try:
        result = await mfa.confirm_enrollment(user_id=user_id, totp_code=body.code)
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    return {
        "enrolled": True,
        "backup_codes": result["backup_codes"],
        "warning": "Store these backup codes securely. They will NOT be shown again.",
    }


@router.post("/mfa/verify")
async def mfa_verify(body: MFAVerifyRequest, request: Request, response: Response):
    """
    Verify a TOTP code or backup code to elevate the current session.
    Must be called after login if MFA is enrolled.
    """
    user_id, _ = await _require_authenticated_user(request)
    mfa = get_mfa_service()

    from services.security.auth_backoff import get_auth_backoff_service
    backoff_svc = get_auth_backoff_service()
    identifier = f"mfa:{user_id}"

    # Enforce lockout delay check
    await backoff_svc.check_backoff(request, identifier=identifier)

    try:
        ok = await mfa.verify(user_id=user_id, code=body.code)
        if not ok:
            await backoff_svc.record_failure(request, identifier=identifier)
            raise HTTPException(status_code=401, detail="MFA verification failed")
    except Exception as exc:
        await backoff_svc.record_failure(request, identifier=identifier)
        raise

    # Clear lockout status on success
    await backoff_svc.record_success(request, identifier=identifier)

    # Elevate session
    sess_mgr = get_session_manager()
    sid = request.cookies.get(SESSION_COOKIE_NAME)
    if sid:
        try:
            await sess_mgr.mark_mfa_verified(sid)
        except ValueError:
            pass  # Session may have expired; not fatal

    return {"mfa_verified": True}


@router.get("/mfa/status")
async def mfa_status(request: Request):
    """Check MFA enrollment status for the current user."""
    user_id, _ = await _require_authenticated_user(request)
    mfa = get_mfa_service()
    enrolled = await mfa.is_enrolled(user_id)
    return {"enrolled": enrolled, "user_id": user_id}


@router.delete("/mfa")
async def mfa_revoke(
    request: Request,
    mfa_payload: dict = Depends(__import__('dependencies', fromlist=['require_mfa']).require_mfa),
):
    """
    Revoke MFA for current user.

    SECURITY (AUTH-C1): Requires a fully MFA-verified session — a stolen Bearer
    token alone cannot disable MFA. The `require_mfa` dependency checks the
    Supabase AMR claim for a `totp` or `webauthn` entry in the current JWT,
    meaning the user must have completed MFA verification AFTER login before
    this endpoint will respond. This prevents an attacker with a stolen access
    token from silently downgrading the account to password-only auth.
    """
    user_id, _ = await _require_authenticated_user(request)
    mfa = get_mfa_service()
    await mfa.revoke(user_id)
    logger.warning("auth/mfa: MFA revoked for user=%s by verified MFA session", user_id)
    return {"revoked": True}


# ── Device Registry (Active Sessions) ───────────────────────────

@router.get("/sessions")
async def get_active_sessions(request: Request):
    """
    Get all active sessions (token families) for the current user.
    Powers the user-facing Device Registry UI.
    """
    user_id, _ = await _require_authenticated_user(request)
    store = get_secure_token_store()
    sessions = await store.list_sessions(user_id)
    return {"sessions": sessions}


@router.delete("/sessions/{family_id}")
async def revoke_session(family_id: str, request: Request):
    """
    Revoke a specific active session by its family ID.
    """
    user_id, _ = await _require_authenticated_user(request)
    store = get_secure_token_store()
    
    # We pass user_id to ensure a user can only revoke their own families
    await store.revoke_family(family_id, user_id)
    logger.info("auth/sessions: User %s revoked session family %s", user_id, family_id)
    return {"revoked": True, "family_id": family_id}


# ── Secret rotation endpoints (admin only) ─────────────────────

@router.post("/secrets/rotate")
async def rotate_secret_key(request: Request):
    """
    Rotate the JWT signing key (admin only).
    Old key remains valid for 15 minutes (grace period).
    All active sessions are force-revoked.
    """
    await _require_admin(request)

    svc = get_secret_rotation_service()
    new_key = await svc.rotate_secret_key()

    return {
        "rotated": True,
        "grace_period_seconds": 900,
        "message": "SECRET_KEY rotated. All sessions force-revoked. Old key valid for 15 min.",
        "new_key_hint": new_key[:8] + "...",
    }


@router.post("/secrets/rotate-api-key")
async def rotate_api_key(request: Request, tenant_id: str):
    """Rotate API key for a specific tenant (admin only)."""
    await _require_admin(request)

    svc = get_secret_rotation_service()
    new_key = await svc.rotate_api_key(tenant_id=tenant_id)

    return {
        "rotated": True,
        "tenant_id": tenant_id,
        "new_key": new_key,   # Return new key ONCE for distribution
    }


# ── Auth helpers ───────────────────────────────────────────────

async def _require_authenticated_user(request: Request) -> tuple[str, Optional[str]]:
    """Extract user_id + email from Bearer JWT or session cookie. 401 if missing."""
    # Try Bearer token
    auth = request.headers.get("Authorization", "")
    user_id, email = None, None
    if auth.lower().startswith("bearer "):
        raw_jwt = auth.split(None, 1)[1]
        store = get_secure_token_store()
        claims = await store.validate_access_token(raw_jwt)
        if claims:
            user_id, email = str(claims.get("sub", "")), claims.get("email")

    # Try session cookie
    if not user_id:
        sid = request.cookies.get(SESSION_COOKIE_NAME)
        if sid:
            fp = session_fingerprint(request)
            sess = await get_session_manager().load(sid, fp)
            if sess:
                user_id, email = sess.user_id, None

    if not user_id:
        raise HTTPException(401, "Authentication required")

    # Check ChallengeRegistry for step-up challenge flag!
    from services.security.challenge_registry import get_challenge_registry
    registry = get_challenge_registry()
    if registry.is_step_up_required(user_id):
        # Create challenge id to return to client
        challenge_id = registry.create_challenge(user_id, scope="impossible_travel")
        raise HTTPException(
            status_code=403,
            detail={
                "error": "challenge_required",
                "challenge_id": challenge_id,
                "message": "Security step-up verification required due to anomalous activity."
            }
        )

    return user_id, email


async def _require_admin(request: Request) -> str:
    """Require admin or org_owner role. Returns user_id or raises 403."""
    user_id, _ = await _require_authenticated_user(request)
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        from services.auth_service import _extract_role_from_payload
        store = get_secure_token_store()
        claims = await store.validate_access_token(auth.split(None, 1)[1])
        if claims:
            role = _extract_role_from_payload(claims)
            if role in ("admin", "org_owner"):
                return user_id
    raise HTTPException(status_code=403, detail="Admin access required")


# -- VS Code Extension OAuth2 PKCE Flow -------------------------------------
#
# RFC 7636-COMPLIANT design (P0-1 fix):
#
#   EXTENSION side (client owns the verifier - RFC S4.1):
#     1. Generate code_verifier = crypto random 96 bytes, base64url-encoded
#     2. code_challenge = base64url(SHA256(code_verifier))
#     3. Call GET /auth/vscode/start?code_challenge=<challenge>&code_challenge_method=S256
#     4. Open auth_url in system browser
#     5. URI handler receives vscode://.../auth?code=<otp>
#     6. POST /auth/vscode/token { otp_code, code_verifier }
#        → receives { access_token }
#     7. auth.signIn(access_token)
#
#   BACKEND side (stores challenge only - RFC S4.3):
#     /auth/vscode/start  → accepts code_challenge, stores { code_challenge, redirect_uri } in Redis
#     /auth/vscode/callback → validates state, issues JWT, stores in Redis as OTP, redirects with ?code=<otp>
#     /auth/vscode/token  → validates OTP + code_verifier (S256 challenge check), returns JWT
#
# P0-2 fix: JWT never appears in any URI - OTP code is a 32-byte random opaque token
#           with 60-second TTL, deleted on first use.
# P2-5 fix: state removed from start response - client never needs it.
# ---------------------------------------------------------------------------

_VSCODE_EXTENSION_ID = os.getenv(
    "VSCODE_EXTENSION_ID",
    "promptpilot.promptpilot-vscode",  # Must match package.json publisher.name
)
# APP_BASE_URL: set this to your real production URL in the deployment environment.
# Example: APP_BASE_URL=https://app.promptpilot.ai
_APP_BASE_URL = os.getenv("APP_BASE_URL", "https://app.promptpilot.ai")
_VSCODE_AUTH_REDIRECT = os.getenv(
    "VSCODE_AUTH_REDIRECT_URI", f"{_APP_BASE_URL}/auth/vscode/callback"
)
_VSCODE_OTP_TTL = int(os.getenv("VSCODE_OTP_TTL_SECONDS", "60"))   # one-time code lifetime


class VSCodeStartRequest(BaseModel):
    code_challenge: str
    code_challenge_method: str = "S256"
    client_state: str  # ISSUE-19

class VSCodeAuthStartResponse(BaseModel):
    """P2-5: state omitted; client never needs it (validation is server-side)."""
    auth_url: str
    expires_in: int = 600   # matches PKCE state Redis TTL


@router.post("/vscode/start", response_model=VSCodeAuthStartResponse)
async def vscode_auth_start(
    request: Request,
    body: VSCodeStartRequest,
):
    """
    Initiate RFC 7636-compliant OAuth2 PKCE flow.
    ISSUE-08: POST endpoint so challenge isn't logged in URLs.
    ISSUE-19: client_state ensures the flow is completed by the initiator.
    """
    from services.distributed_rate_limiter import get_rate_limiter
    await get_rate_limiter().check(request, scope="auth_vscode_start")

    if body.code_challenge_method != "S256":
        raise HTTPException(status_code=400, detail="Only S256 code_challenge_method is supported")

    import re
    if not re.match(r'^[A-Za-z0-9_\-]{43,128}$', body.code_challenge):
        raise HTTPException(status_code=400, detail="Invalid code_challenge format")

    import json as _json
    pkce_store = _get_pkce_store(request)
    redis = pkce_store._r
    state_record = {
        "state": body.client_state,
        "code_challenge": body.code_challenge,
        "code_challenge_method": "S256",
        "redirect_uri": _VSCODE_AUTH_REDIRECT,
    }
    PKCE_STATE_TTL_SEC = 600
    await redis.setex(
        f"pkce:state:{body.client_state}",
        PKCE_STATE_TTL_SEC,
        _json.dumps(state_record),
    )

    from urllib.parse import urlencode
    params = {
        "response_type": "code",
        "state": body.client_state,
        "code_challenge": body.code_challenge,
        "code_challenge_method": "S256",
        "redirect_uri": _VSCODE_AUTH_REDIRECT,
        "scope": "openid profile email",
        "prompt": "select_account",
    }
    login_url = f"{_APP_BASE_URL}/auth/vscode/login?{urlencode(params)}"

    logger.info("vscode_auth_start: state=%s... challenge_prefix=%s...", body.client_state[:8], body.code_challenge[:8])
    return VSCodeAuthStartResponse(auth_url=login_url, expires_in=PKCE_STATE_TTL_SEC)


@router.get("/vscode/callback")
async def vscode_auth_callback(
    request: Request,
    code: str,
    state: str,
    error: Optional[str] = None,
):
    """
    OAuth2 callback - validates state + auth code, issues OTP, redirects to extension.

    P0-2 FIX: Does NOT embed the JWT in the redirect URI.
    Instead, issues a 60-second single-use OTP code:
        vscode://<extensionId>/auth?code=<otp_code>
    The extension then calls POST /auth/vscode/token to exchange the OTP for the JWT.
    The JWT never appears in any URL, header, or log.

    Security:
      - State validated against Redis (replay-safe, single-use).
      - OTP is 256-bit random, 60-second TTL, deleted on first use.
      - vscode:// redirect is hard-coded - open redirect is impossible.
    """
    from fastapi.responses import RedirectResponse
    import json as _json

    def _error_redirect(err_code: str) -> RedirectResponse:
        uri = f"vscode://{_VSCODE_EXTENSION_ID}/auth?error={err_code}"
        return RedirectResponse(url=uri, status_code=302)

    if error:
        logger.warning("vscode_auth_callback: IdP error=%s", error)
        return _error_redirect(error)

    if not code or not state:
        return _error_redirect("missing_params")

    # Validate state (CSRF guard) - also confirms the PKCE session exists
    pkce_store = _get_pkce_store(request)
    redis = pkce_store._r
    
    # ISSUE-01: Atomic verify and delete state (replay prevention)
    LUA_GETDEL = "local v = redis.call('GET', KEYS[1]); if v then redis.call('DEL', KEYS[1]) end; return v;"
    raw = await redis.eval(LUA_GETDEL, 1, f"pkce:state:{state}")
    if not raw:
        logger.warning("vscode_auth_callback: state not found or expired state=%s...", state[:8])
        return _error_redirect("state_invalid")

    state_record = _json.loads(raw)

    # ISSUE-02: Exchange opaque auth_code for JWT.
    # (Fallback to verify raw code to support older active browser tabs during deploy).
    raw_jwt = await redis.eval(LUA_GETDEL, 1, f"auth_code:{code}")
    from auth import verify_token
    if raw_jwt:
        payload = await verify_token(raw_jwt.decode("utf-8"))
    else:
        payload = await verify_token(code)
        
    if payload is None:
        logger.warning("vscode_auth_callback: token verification failed")
        return _error_redirect("invalid_token")

    user_id = str(payload.get("sub", ""))
    if not user_id:
        return _error_redirect("no_subject")

    roles: list[str] = []
    app_meta = payload.get("app_metadata") or {}
    if isinstance(app_meta.get("roles"), list):
        roles = [str(r) for r in app_meta["roles"]]

    # ISSUE-03: DO NOT issue token here.
    # We defer issuance to /vscode/token so we can bind it to the extension's device fingerprint.
    otp_code = secrets.token_urlsafe(32)   # 256-bit random
    otp_key = f"vscode:otp:{otp_code}"
    otp_payload = _json.dumps({
        "user_id": user_id,
        "roles": roles,
        "state_challenge": state_record.get("code_challenge"),  # bound to this PKCE session
    })
    await redis.setex(otp_key, _VSCODE_OTP_TTL, otp_payload)

    logger.info("vscode_auth_callback: OTP issued for user_id=%s...", user_id[:8])

    # Redirect to extension with opaque code only - JWT stays server-side
    redirect_uri = f"vscode://{_VSCODE_EXTENSION_ID}/auth?code={otp_code}"
    return RedirectResponse(url=redirect_uri, status_code=302)


class VSCodeTokenRequest(BaseModel):
    otp_code: str
    code_verifier: str


class VSCodeTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    expires_in: int


async def verify_dpop_proof(request: Request) -> Optional[str]:
    dpop_header = request.headers.get("dpop")
    if not dpop_header:
        return None
    
    import jwt
    import hashlib
    import base64
    import json
    from jwt import PyJWK
    
    try:
        header = jwt.get_unverified_header(dpop_header)
        jwk_dict = header.get("jwk")
        if not jwk_dict:
            logger.warning("verify_dpop_proof: missing jwk in DPoP header")
            return None
            
        jwk = PyJWK(jwk_dict)
        jwt.decode(dpop_header, jwk.key, algorithms=["RS256", "ES256", "PS256"], options={"verify_aud": False})
        
        required_keys = {}
        if jwk_dict.get("kty") == "RSA":
            required_keys = {"e": jwk_dict["e"], "kty": "RSA", "n": jwk_dict["n"]}
        elif jwk_dict.get("kty") == "EC":
            required_keys = {"crv": jwk_dict["crv"], "kty": "EC", "x": jwk_dict["x"], "y": jwk_dict["y"]}
        else:
            return None
            
        json_str = json.dumps(required_keys, separators=(',', ':'), sort_keys=True)
        jkt_hash = hashlib.sha256(json_str.encode("utf-8")).digest()
        return base64.urlsafe_b64encode(jkt_hash).rstrip(b'=').decode("ascii")
    except Exception as e:
        logger.warning(f"verify_dpop_proof: invalid DPoP proof - {e}")
        return None

@router.post("/vscode/token", response_model=VSCodeTokenResponse)
async def vscode_exchange_token(
    request: Request,
    body: VSCodeTokenRequest,
    jkt: Optional[str] = Depends(verify_dpop_proof)
):
    """
    ISSUE-01: Atomic GETDEL.
    ISSUE-03: Defer token issuance to here for accurate device fingerprint.
    ISSUE-17: Cross-origin guard.
    ISSUE-18: Device info logged.
    """
    from services.distributed_rate_limiter import get_rate_limiter
    import json as _json
    await get_rate_limiter().check(request, scope="auth_vscode_token")

    # ISSUE-17: Cross-origin guard. Extentions normally don't send Origin, 
    # but if sent, must be an allowed scheme.
    origin = request.headers.get("origin")
    if origin and not origin.startswith(("vscode-webview://", "chrome-extension://", "moz-extension://")):
        raise HTTPException(status_code=403, detail="Cross-origin token exchange forbidden")

    pkce_store = _get_pkce_store(request)
    redis = pkce_store._r

    # ISSUE-01: Atomic GETDEL
    LUA_GETDEL = "local v = redis.call('GET', KEYS[1]); if v then redis.call('DEL', KEYS[1]) end; return v;"
    otp_key = f"vscode:otp:{body.otp_code}"
    raw = await redis.eval(LUA_GETDEL, 1, otp_key)
    
    if not raw:
        logger.warning("vscode_exchange_token: OTP not found or expired")
        raise HTTPException(status_code=401, detail="OTP expired or invalid")

    otp_data = _json.loads(raw)
    stored_challenge = otp_data.get("state_challenge", "")

    # RFC 7636 S4.6 - verify code_verifier proves ownership of the challenge
    from services.oauth2_pkce import verify_code_challenge
    if not stored_challenge or not verify_code_challenge(body.code_verifier, stored_challenge):
        logger.error("vscode_exchange_token: PKCE verifier mismatch")
        raise HTTPException(status_code=401, detail="PKCE verification failed")

    # ISSUE-03: Bind to the actual extension device (using X-Device-Id from headers)
    device_id = request.headers.get("X-Device-Id", "")
    client_version = request.headers.get("X-Client-Version", "unknown")
    
    store = get_secure_token_store()
    
    # ISSUE-23: Device Registry Upsert and Revocation Check
    import uuid
    from datetime import datetime, timezone
    from database.models import AsyncSessionLocal, UserDevice
    from sqlalchemy import select
    
    async with AsyncSessionLocal() as db:
        user_id_int = int(otp_data["user_id"])
        stmt = select(UserDevice).where(UserDevice.user_id == user_id_int, UserDevice.device_id == device_id)
        result = await db.execute(stmt)
        device = result.scalars().first()
        
        if device:
            if device.is_revoked:
                logger.warning("vscode_exchange_token: Device %s is revoked for user %s", device_id, user_id_int)
                raise HTTPException(status_code=401, detail="Device has been revoked")
            device.last_seen_at = datetime.now(timezone.utc).replace(tzinfo=None)
            device.client_version = client_version
        else:
            device = UserDevice(
                id=str(uuid.uuid4()),
                user_id=user_id_int,
                device_id=device_id,
                client_version=client_version
            )
            db.add(device)
        await db.commit()

    try:
        tokens = await store.issue(
            user_id=otp_data["user_id"],
            fingerprint=device_id,
            roles=otp_data.get("roles"),
            jkt=jkt
        )
    except RuntimeError as exc:
        logger.error("vscode_exchange_token: token issue failed: %s", exc)
        raise HTTPException(status_code=500, detail="Token generation failed")

    logger.info(
        "vscode_exchange_token: PKCE verified, issued token for device_id=%s version=%s",
        device_id, client_version
    )
    return VSCodeTokenResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=tokens.access_expires_in,
    )


@router.post("/vscode/refresh", response_model=VSCodeTokenResponse)
async def vscode_refresh_tokens(
    body: ExtensionRefreshRequest, 
    request: Request,
    jkt: Optional[str] = Depends(verify_dpop_proof)
):
    """
    ISSUE-11: Validate refresh using device fingerprint.
    ISSUE-07: Family tracking handled by SecureTokenStore.
    """
    from services.distributed_rate_limiter import get_rate_limiter
    await get_rate_limiter().check(request, scope="auth_vscode_refresh")

    store = get_secure_token_store()
    # ISSUE-11: Match fingerprint strategy from issuance
    device_id = request.headers.get("X-Device-Id", "")
    try:
        tokens = await store.refresh(refresh_token=body.refresh_token, fingerprint=device_id, jkt=jkt)
    except ValueError as exc:
        if "reuse" in str(exc).lower():
            logger.error("vscode_refresh_tokens: Token reuse detected for device %s", device_id)
            raise HTTPException(status_code=401, detail="Refresh token reuse detected — all sessions revoked")
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")
    except RuntimeError as exc:
        logger.error("auth/vscode/refresh: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Token service temporarily unavailable",
            headers={"Retry-After": "10"},
        )
        
    # ISSUE-23: Device Registry Upsert and Revocation Check
    import uuid
    import jwt
    from datetime import datetime, timezone
    from database.models import AsyncSessionLocal, UserDevice
    from sqlalchemy import select
    
    # decode the new access token to get user_id (it's safe as we just issued it)
    decoded = jwt.decode(tokens.access_token, options={"verify_signature": False})
    user_id_int = int(decoded.get("sub"))
    client_version = request.headers.get("X-Client-Version", "unknown")

    async with AsyncSessionLocal() as db:
        stmt = select(UserDevice).where(UserDevice.user_id == user_id_int, UserDevice.device_id == device_id)
        result = await db.execute(stmt)
        device = result.scalars().first()
        
        if device:
            if device.is_revoked:
                logger.warning("vscode_refresh_tokens: Device %s is revoked for user %s", device_id, user_id_int)
                raise HTTPException(status_code=401, detail="Device has been revoked")
            device.last_seen_at = datetime.now(timezone.utc).replace(tzinfo=None)
            device.client_version = client_version
        else:
            device = UserDevice(
                id=str(uuid.uuid4()),
                user_id=user_id_int,
                device_id=device_id,
                client_version=client_version
            )
            db.add(device)
        await db.commit()

    return VSCodeTokenResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=tokens.access_expires_in,
    )
