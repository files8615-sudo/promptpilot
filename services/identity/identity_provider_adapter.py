"""
Identity Provider Adapter — Phase 8: Enterprise SSO Extensibility
=================================================================

Defines the IdentityProviderAdapter abstract base class and built-in
implementations. New providers (SAML, OIDC, Microsoft Entra, Okta)
plug in WITHOUT changing the runtime auth flow.

Architecture:
  - IdentityProviderAdapter    ← abstract base
  - SupabaseAdapter            ← default (Google + GitHub via Supabase federation)
  - SAMLAdapter                ← enterprise SAML 2.0
  - OIDCAdapter                ← generic OIDC (Entra, Okta, etc.)
  - IdentityProviderRegistry   ← runtime registry for all adapters

Usage:
    registry = IdentityProviderRegistry()
    registry.register(SAMLAdapter(config))

    adapter = registry.get_for_org(org_id)
    identity = await adapter.exchange_code(code, pkce_verifier)
    user_info = await adapter.get_user_info(identity.access_token_opaque)

SECURITY:
  - Adapters NEVER return raw OAuth tokens to callers.
  - All token storage is delegated to Supabase Auth server-side.
  - The runtime always validates Supabase-issued JWTs; adapters only
    participate in the initial user resolution flow.
"""

from __future__ import annotations

import abc
import hashlib
import logging
import secrets
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class ProviderIdentity:
    """
    Normalized identity returned by any provider adapter after authentication.
    Never contains raw OAuth tokens.
    """
    provider:          str                       # google | github | saml | okta | entra
    provider_user_id:  str                       # stable, unique ID from IdP (NOT email)
    email:             Optional[str]  = None     # informational only
    display_name:      Optional[str]  = None
    avatar_url:        Optional[str]  = None
    groups:            List[str]      = field(default_factory=list)   # SAML groups / OIDC roles
    raw_claims:        Dict[str, Any] = field(default_factory=dict)   # raw assertion (read-only)
    mfa_verified:      bool           = False
    session_metadata:  Dict[str, Any] = field(default_factory=dict)


@dataclass
class PKCEChallenge:
    """PKCE parameters for the OAuth authorization URL."""
    state:          str
    code_verifier:  str
    code_challenge: str
    redirect_uri:   str
    auth_url:       str


@dataclass
class ProviderConfig:
    """Configuration for an identity provider adapter."""
    provider_type:     str                        # saml | oidc | google | github | entra | okta
    org_id:            Optional[int] = None       # None = global/default
    display_name:      str           = ""
    is_active:         bool          = True
    enforced:          bool          = False       # Force SSO for this org
    extra:             Dict[str, Any] = field(default_factory=dict)


# ── Abstract Base ─────────────────────────────────────────────────────────────

class IdentityProviderAdapter(abc.ABC):
    """
    Abstract identity provider adapter.

    Every enterprise SSO provider implements this interface.
    Adding a new provider = creating a subclass + registering it.
    The runtime auth flow (JWT validation) never changes.
    """

    @property
    @abc.abstractmethod
    def provider_type(self) -> str:
        """Return provider type string: google | github | saml | oidc | entra | okta."""

    @property
    def display_name(self) -> str:
        return self.provider_type.title()

    @abc.abstractmethod
    async def build_auth_url(
        self,
        redirect_uri: str,
        extra_scopes: Optional[List[str]] = None,
    ) -> PKCEChallenge:
        """
        Build the OAuth/SAML authorization URL with PKCE.
        Returns PKCEChallenge containing state, verifier, and the URL to redirect to.
        """

    @abc.abstractmethod
    async def handle_callback(
        self,
        code: str,
        state: str,
        code_verifier: str,
        redirect_uri: str,
    ) -> ProviderIdentity:
        """
        Exchange the auth code for an identity.
        MUST NOT store raw access/refresh tokens.
        Returns normalized ProviderIdentity.
        """

    @abc.abstractmethod
    async def get_user_info(self, opaque_session_ref: str) -> Optional[ProviderIdentity]:
        """Fetch refreshed user info using an opaque session reference."""

    async def provision_user_identity(
        self,
        identity: ProviderIdentity,
        db,
    ) -> Optional[int]:
        """
        Idempotently create or update UserIdentity + User records.
        Returns local user_id.

        Default implementation uses the UserIdentity table with
        (provider, provider_user_id) uniqueness.
        """
        try:
            from sqlalchemy import select
            from database.identity_models import UserIdentity
            from database.models import User

            stmt = (
                select(UserIdentity)
                .where(UserIdentity.provider == identity.provider)
                .where(UserIdentity.provider_user_id == identity.provider_user_id)
            )
            res = await db.execute(stmt)
            existing = res.scalars().first()

            if existing:
                # Update informational fields
                existing.email        = identity.email
                existing.display_name = identity.display_name
                existing.avatar_url   = identity.avatar_url
                from datetime import datetime, timezone
                existing.last_seen_at = datetime.now(timezone.utc).replace(tzinfo=None)
                await db.commit()
                return existing.user_id

            # Provision new user
            import secrets as _secrets
            placeholder_email = (
                identity.email
                or f"{identity.provider}_{identity.provider_user_id}@sso.placeholder.local"
            )
            user = User(
                username        = f"{identity.provider}:{identity.provider_user_id}",
                email           = placeholder_email,
                hashed_password = hashlib.sha256(_secrets.token_bytes(32)).hexdigest(),
                is_active       = True,
            )
            db.add(user)
            await db.flush()

            uid_row = UserIdentity(
                user_id          = user.id,
                provider         = identity.provider,
                provider_user_id = identity.provider_user_id,
                email            = identity.email,
                display_name     = identity.display_name,
                avatar_url       = identity.avatar_url,
                is_primary       = True,
                metadata_        = identity.raw_claims,
            )
            db.add(uid_row)
            await db.commit()

            logger.info(
                "identity_provider.provisioned provider=%s uid=%s user_id=%s",
                identity.provider, identity.provider_user_id, user.id,
            )
            return user.id

        except Exception as exc:
            logger.error("identity_provider.provision_error: %s", exc)
            await db.rollback()
            return None

    def _generate_pkce(self) -> tuple[str, str, str]:
        """Generate (state, code_verifier, code_challenge) for PKCE S256."""
        import base64
        state         = secrets.token_urlsafe(32)
        verifier      = secrets.token_urlsafe(64)
        challenge_raw = hashlib.sha256(verifier.encode()).digest()
        challenge     = base64.urlsafe_b64encode(challenge_raw).rstrip(b"=").decode()
        return state, verifier, challenge


# ── Supabase Adapter (Default) ────────────────────────────────────────────────

class SupabaseAdapter(IdentityProviderAdapter):
    """
    Default adapter for Supabase-federated OAuth (Google, GitHub).

    The frontend initiates the Supabase OAuth flow. The backend only
    validates Supabase-issued JWTs. This adapter handles post-JWT
    identity provisioning from the JWT claims.

    NO manual OAuth callback — Supabase handles the full OAuth round-trip.
    """

    @property
    def provider_type(self) -> str:
        return "supabase"

    @property
    def display_name(self) -> str:
        return "Supabase (Google / GitHub)"

    async def build_auth_url(self, redirect_uri: str, extra_scopes=None) -> PKCEChallenge:
        """Not used — frontend initiates Supabase OAuth flow directly."""
        raise NotImplementedError(
            "SupabaseAdapter does not issue auth URLs. "
            "The frontend uses supabase.auth.signInWithOAuth()."
        )

    async def handle_callback(self, code, state, code_verifier, redirect_uri) -> ProviderIdentity:
        """Not used — Supabase handles the callback internally."""
        raise NotImplementedError(
            "SupabaseAdapter does not handle callbacks directly. "
            "The backend receives a Supabase JWT and extracts identity from claims."
        )

    async def get_user_info(self, opaque_session_ref: str) -> Optional[ProviderIdentity]:
        return None

    async def identity_from_jwt_claims(self, claims: Dict[str, Any]) -> ProviderIdentity:
        """
        Extract ProviderIdentity from a validated Supabase JWT payload.
        Called after JWT verification in the auth flow.
        """
        app_meta   = claims.get("app_metadata", {}) or {}
        user_meta  = claims.get("user_metadata", {}) or {}

        # Supabase encodes the original provider in app_metadata
        provider   = app_meta.get("provider", "email")
        # For federated identities, Supabase stores the provider sub
        # in identities[0].id or falls back to the JWT sub
        identities = app_meta.get("identities", [])
        provider_uid = (
            identities[0].get("id") if identities
            else claims.get("sub", "")
        )

        return ProviderIdentity(
            provider         = provider,
            provider_user_id = str(provider_uid),
            email            = claims.get("email"),
            display_name     = user_meta.get("full_name") or user_meta.get("name"),
            avatar_url       = user_meta.get("avatar_url"),
            mfa_verified     = bool(claims.get("aal") == "aal2"),
            raw_claims       = claims,
        )


# ── SAML Adapter (Enterprise) ─────────────────────────────────────────────────

class SAMLAdapter(IdentityProviderAdapter):
    """
    SAML 2.0 identity provider adapter.

    Plugs enterprise SAML IdPs (Okta, Entra, PingFederate, ADFS) into the platform
    without touching the JWT validation runtime. After SAML assertion validation,
    a Supabase session is created and a standard Supabase JWT is issued.

    Configuration is loaded from the sso_configurations table per org.
    """

    def __init__(self, config: ProviderConfig) -> None:
        self._config = config

    @property
    def provider_type(self) -> str:
        return "saml"

    @property
    def display_name(self) -> str:
        return self._config.display_name or "SAML 2.0"

    async def build_auth_url(self, redirect_uri: str, extra_scopes=None) -> PKCEChallenge:
        """
        Build SAML AuthnRequest URL.
        Uses the SSO URL from the org's sso_configurations record.
        """
        state, verifier, challenge = self._generate_pkce()
        sso_url = self._config.extra.get("saml_sso_url", "")
        # In production: sign the AuthnRequest with the SP private key,
        # build the SAMLRequest parameter, and append to sso_url.
        # This is a stub — full SAML requires python3-saml or pysaml2.
        auth_url = (
            f"{sso_url}?SAMLRequest=<encoded>&RelayState={state}"
            f"&redirect_uri={redirect_uri}"
        )
        return PKCEChallenge(
            state=state,
            code_verifier=verifier,
            code_challenge=challenge,
            redirect_uri=redirect_uri,
            auth_url=auth_url,
        )

    async def handle_callback(self, code, state, code_verifier, redirect_uri) -> ProviderIdentity:
        """
        Validate SAML response/assertion.

        Production implementation uses python3-saml OneLogin_Saml2_Auth.
        This stub returns a typed placeholder demonstrating the interface.
        """
        # TODO: integrate python3-saml / pysaml2
        # response = OneLogin_Saml2_Auth(request, settings)
        # response.process_response()
        # attributes = response.get_attributes()
        raise NotImplementedError(
            "SAMLAdapter.handle_callback requires python3-saml integration. "
            "See: https://github.com/SAML-Toolkits/python3-saml"
        )

    async def get_user_info(self, opaque_session_ref: str) -> Optional[ProviderIdentity]:
        return None  # SAML is stateless; re-authenticate via IdP


# ── OIDC Adapter (Entra / Okta / Generic) ────────────────────────────────────

class OIDCAdapter(IdentityProviderAdapter):
    """
    Generic OIDC adapter for Microsoft Entra ID, Okta, and any
    standards-compliant OIDC provider.

    Discovery URL is used to auto-configure endpoints.
    """

    def __init__(self, config: ProviderConfig) -> None:
        self._config = config
        self._discovery: Optional[Dict[str, Any]] = None

    @property
    def provider_type(self) -> str:
        return self._config.extra.get("oidc_provider_type", "oidc")

    @property
    def display_name(self) -> str:
        return self._config.display_name or "OIDC"

    async def _load_discovery(self) -> Dict[str, Any]:
        """Load OIDC discovery document (cached)."""
        if self._discovery:
            return self._discovery
        discovery_url = self._config.extra.get("oidc_discovery_url", "")
        import httpx
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(discovery_url)
            resp.raise_for_status()
            self._discovery = resp.json()
        return self._discovery

    async def build_auth_url(self, redirect_uri: str, extra_scopes=None) -> PKCEChallenge:
        state, verifier, challenge = self._generate_pkce()
        discovery = await self._load_discovery()
        auth_endpoint = discovery["authorization_endpoint"]
        client_id     = self._config.extra.get("oidc_client_id", "")
        scopes        = " ".join(["openid", "email", "profile"] + (extra_scopes or []))
        auth_url = (
            f"{auth_endpoint}?response_type=code"
            f"&client_id={client_id}"
            f"&redirect_uri={redirect_uri}"
            f"&scope={scopes}"
            f"&state={state}"
            f"&code_challenge={challenge}"
            f"&code_challenge_method=S256"
        )
        return PKCEChallenge(
            state=state, code_verifier=verifier,
            code_challenge=challenge, redirect_uri=redirect_uri, auth_url=auth_url,
        )

    async def handle_callback(
        self, code: str, state: str, code_verifier: str, redirect_uri: str,
    ) -> ProviderIdentity:
        """Exchange OIDC code for identity (PKCE S256)."""
        import httpx
        discovery   = await self._load_discovery()
        token_url   = discovery["token_endpoint"]
        client_id   = self._config.extra.get("oidc_client_id", "")
        # Client secret should be fetched from a vault, never from env directly
        client_secret = self._config.extra.get("oidc_client_secret_ref", "")

        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(token_url, data={
                "grant_type":    "authorization_code",
                "code":          code,
                "redirect_uri":  redirect_uri,
                "client_id":     client_id,
                "client_secret": client_secret,
                "code_verifier": code_verifier,
            })
            resp.raise_for_status()
            tokens = resp.json()

        # Decode ID token (validated by Supabase — we just extract claims)
        id_token = tokens.get("id_token", "")
        # Minimal decode without verification — Supabase will re-validate
        import base64, json as _json
        parts    = id_token.split(".")
        pad      = len(parts[1]) % 4
        payload  = _json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (4 - pad) if pad else parts[1]))

        return ProviderIdentity(
            provider         = self.provider_type,
            provider_user_id = str(payload.get("sub", "")),
            email            = payload.get("email"),
            display_name     = payload.get("name"),
            avatar_url       = payload.get("picture"),
            mfa_verified     = "amr" in payload and "mfa" in str(payload.get("amr", [])),
            raw_claims       = payload,
        )

    async def get_user_info(self, opaque_session_ref: str) -> Optional[ProviderIdentity]:
        return None


# ── Registry ──────────────────────────────────────────────────────────────────

class IdentityProviderRegistry:
    """
    Runtime registry for all identity provider adapters.

    Adapters are registered at startup and looked up per-org.
    The default (Supabase) adapter is always available.

    New providers plug in here without modifying the auth middleware.
    """

    def __init__(self) -> None:
        self._global: Dict[str, IdentityProviderAdapter] = {}
        self._by_org: Dict[int, IdentityProviderAdapter] = {}
        # Register default
        self._global["supabase"] = SupabaseAdapter()

    def register(self, adapter: IdentityProviderAdapter, org_id: Optional[int] = None) -> None:
        """
        Register a provider adapter.
        If org_id is provided, the adapter is org-specific (enterprise SSO).
        Otherwise it is available globally.
        """
        if org_id is not None:
            self._by_org[org_id] = adapter
            logger.info(
                "identity_registry.registered provider=%s org_id=%s",
                adapter.provider_type, org_id,
            )
        else:
            self._global[adapter.provider_type] = adapter
            logger.info("identity_registry.registered provider=%s (global)", adapter.provider_type)

    def get_for_org(self, org_id: Optional[int]) -> IdentityProviderAdapter:
        """
        Get the adapter for an org. Falls back to the global Supabase adapter
        if no org-specific adapter is registered.
        """
        if org_id and org_id in self._by_org:
            return self._by_org[org_id]
        return self._global["supabase"]

    def get_by_type(self, provider_type: str) -> Optional[IdentityProviderAdapter]:
        return self._global.get(provider_type)

    async def load_from_db(self) -> None:
        """
        Load all active SSO configurations from the database and register adapters.
        Called at application startup.
        """
        try:
            from database.models import AsyncSessionLocal
            from database.identity_models import SSOConfiguration
            from sqlalchemy import select

            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(SSOConfiguration).where(SSOConfiguration.is_active == True)  # noqa
                )
                configs = result.scalars().all()

            for sso_cfg in configs:
                extra = {
                    "saml_sso_url":           sso_cfg.saml_sso_url,
                    "saml_entity_id":         sso_cfg.saml_entity_id,
                    "saml_certificate_hash":  sso_cfg.saml_certificate_hash,
                    "saml_attribute_map":     sso_cfg.saml_attribute_map or {},
                    "oidc_client_id":         sso_cfg.oidc_client_id,
                    "oidc_discovery_url":     sso_cfg.oidc_discovery_url,
                    "oidc_scopes":            sso_cfg.oidc_scopes or [],
                    "oidc_provider_type":     sso_cfg.provider_type,
                }
                cfg = ProviderConfig(
                    provider_type = sso_cfg.provider_type,
                    org_id        = sso_cfg.org_id,
                    display_name  = sso_cfg.display_name or sso_cfg.provider_type.upper(),
                    is_active     = sso_cfg.is_active,
                    enforced      = sso_cfg.enforced,
                    extra         = extra,
                )
                if sso_cfg.provider_type == "saml":
                    adapter = SAMLAdapter(cfg)
                else:
                    adapter = OIDCAdapter(cfg)

                self.register(adapter, org_id=sso_cfg.org_id)

            logger.info("identity_registry.loaded %d SSO config(s) from DB", len(configs))
        except Exception as exc:
            logger.error("identity_registry.load_from_db error: %s", exc)

    def list_providers(self) -> List[Dict[str, Any]]:
        """List all registered adapters (for admin UI)."""
        providers = [
            {"provider_type": k, "org_id": None, "display_name": v.display_name}
            for k, v in self._global.items()
        ]
        providers += [
            {"provider_type": v.provider_type, "org_id": org_id, "display_name": v.display_name}
            for org_id, v in self._by_org.items()
        ]
        return providers


# ── Singleton ─────────────────────────────────────────────────────────────────

_registry: Optional[IdentityProviderRegistry] = None


def get_identity_registry() -> IdentityProviderRegistry:
    """Return the process-level identity provider registry."""
    global _registry
    if _registry is None:
        _registry = IdentityProviderRegistry()
    return _registry
