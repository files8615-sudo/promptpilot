"""secure_config.py -- Unified secrets backend.

Priority order (highest -> lowest):
  1. HashiCorp Vault  (production: dynamic creds + KV-v2)
  2. Environment variables  (CI, local dev)

Vault is used when VAULT_ADDR is set and the pod has a valid
Kubernetes service-account token (injected by the Vault Agent
or available at the standard K8s path).

Dynamic database credentials:
  Vault issues short-lived PostgreSQL roles (TTL=1h).  The
  ``get_database_url()`` helper re-fetches credentials before
  they expire so the application never holds a stale password.
"""
from __future__ import annotations

import os
import json
import time
import logging
import threading
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)

# ── Vault client (optional dependency) ──────────────────────────
try:
    import hvac  # pip install hvac
    _HVAC_AVAILABLE = True
except ImportError:
    _HVAC_AVAILABLE = False

_VAULT_ADDR = os.getenv("VAULT_ADDR", "")
_VAULT_ROLE = os.getenv("VAULT_ROLE", "prompt-api")
_VAULT_DB_ROLE = os.getenv("VAULT_DB_ROLE", "api-role")
_VAULT_KV_PATH = os.getenv("VAULT_KV_PATH", "secret/data/prompt-intel/production")
_K8S_TOKEN_PATH = "/var/run/secrets/kubernetes.io/serviceaccount/token"


def _is_vault_available() -> bool:
    return _HVAC_AVAILABLE and bool(_VAULT_ADDR)


def _build_vault_client() -> "hvac.Client | None":
    """Build an authenticated Vault client using Kubernetes auth."""
    if not _is_vault_available():
        return None
    try:
        client = hvac.Client(url=_VAULT_ADDR, verify=True)
        if os.path.exists(_K8S_TOKEN_PATH):
            with open(_K8S_TOKEN_PATH) as f:
                jwt = f.read().strip()
            client.auth.kubernetes.login(role=_VAULT_ROLE, jwt=jwt)
            logger.info("Vault: authenticated via Kubernetes service-account token")
        elif os.getenv("VAULT_TOKEN"):
            client.token = os.getenv("VAULT_TOKEN")
            logger.info("Vault: using VAULT_TOKEN (dev/CI mode)")
        else:
            logger.warning("Vault: no auth method available -- falling back to env vars")
            return None
        if not client.is_authenticated():
            logger.warning("Vault: client not authenticated -- falling back to env vars")
            return None
        return client
    except Exception as exc:
        logger.warning("Vault: connection failed (%s) -- falling back to env vars", exc)
        return None


class _DynamicDbCredential:
    """Thread-safe holder for a Vault-issued dynamic DB credential.

    Refreshes 5 minutes before expiry so the application never
    experiences a mid-request credential rejection.
    """

    def __init__(self, vault_client: "hvac.Client", db_role: str):
        self._client = vault_client
        self._db_role = db_role
        self._lock = threading.Lock()
        self._url: Optional[str] = None
        self._expires_at: float = 0.0
        self._lease_id: Optional[str] = None

    def get_url(self, pg_host: str, pg_db: str = "prompt_intel") -> str:
        """Return a valid database URL, refreshing credentials if needed."""
        now = time.monotonic()
        # Refresh 5 min before expiry (or on first call)
        if now >= self._expires_at - 300:
            with self._lock:
                if now >= self._expires_at - 300:
                    self._refresh(pg_host, pg_db)
        return self._url  # type: ignore[return-value]

    def _refresh(self, pg_host: str, pg_db: str) -> None:
        try:
            resp = self._client.secrets.database.generate_credentials(
                name=self._db_role, mount_point="database"
            )
            data = resp["data"]
            lease = resp["lease_duration"]  # seconds
            username = data["username"]
            password = data["password"]
            self._lease_id = resp.get("lease_id")
            self._url = (
                f"postgresql://{username}:{password}"
                f"@{pg_host}:5432/{pg_db}?sslmode=verify-full"
            )
            self._expires_at = time.monotonic() + lease
            logger.info(
                "Vault: issued new DB credential username=%s ttl=%ds lease=%s",
                username,
                lease,
                self._lease_id,
            )
        except Exception as exc:
            logger.error("Vault: failed to refresh DB credentials: %s", exc)
            # Keep the old credential until it expires; do not crash.


class SecureConfig:
    """Unified secrets accessor: Vault > environment variables.

    Usage::

        from secure_config import get_secure_config
        cfg = get_secure_config()
        db_url = cfg.get_database_url()    # dynamic or static
        jwt_secret = cfg.get("JWT_SECRET") # KV-v2 or env fallback
    """

    def __init__(self) -> None:
        self._vault: Optional["hvac.Client"] = _build_vault_client()
        self._kv_cache: Dict[str, Any] = {}
        self._kv_fetched_at: float = 0.0
        self._kv_ttl: float = 300.0   # Re-read KV every 5 minutes

        # Dynamic DB credential holder (only if Vault available)
        pg_host = os.getenv("CLOUD_SQL_PRIVATE_IP", "localhost")
        self._dyn_db: Optional[_DynamicDbCredential] = (
            _DynamicDbCredential(self._vault, _VAULT_DB_ROLE)
            if self._vault else None
        )
        self._pg_host = pg_host

        # Always-available fallbacks for non-Vault environments
        self.database_url = os.getenv("DATABASE_URL", "")
        self.supabase_url = os.getenv("SUPABASE_URL", "")
        self.supabase_jwks_api_key = (
            os.getenv("SUPABASE_JWKS_API_KEY")
            or os.getenv("SUPABASE_ANON_KEY")
            or ""
        )

        # Rate limiting config (non-secret, env-only)
        self.tenant_rate_limit_rps = float(os.getenv("TENANT_RATE_LIMIT_RPS", "1.0"))
        self.tenant_rate_limit_burst = int(os.getenv("TENANT_RATE_LIMIT_BURST", "5"))
        self.tenant_rate_limit_window_seconds = int(
            os.getenv("TENANT_RATE_LIMIT_WINDOW_SECONDS", "60")
        )
        self.require_tenant_header = os.getenv(
            "REQUIRE_TENANT_HEADER", "true"
        ).lower() in ("1", "true", "yes")
        self.platform_enforcement_severity = os.getenv(
            "PLATFORM_ENFORCEMENT_SEVERITY", "survivability-first"
        )

    # ── Public API ───────────────────────────────────────────────

    def get_database_url(self) -> str:
        """Return a valid database URL.

        - If Vault is available: returns a dynamically issued credential
          that auto-refreshes before expiry.
        - Otherwise: returns DATABASE_URL from the environment.
        """
        if self._dyn_db:
            return self._dyn_db.get_url(self._pg_host)
        return self.database_url

    def get(self, key: str, default: str = "") -> str:
        """Read a secret from Vault KV-v2 (with 5-min cache) or env."""
        if self._vault:
            self._maybe_refresh_kv()
            if key in self._kv_cache:
                return str(self._kv_cache[key])
        return os.getenv(key, default)


    # ── Internal helpers ─────────────────────────────────────────

    def _maybe_refresh_kv(self) -> None:
        now = time.monotonic()
        if now - self._kv_fetched_at < self._kv_ttl:
            return
        try:
            resp = self._vault.secrets.kv.v2.read_secret_version(  # type: ignore[union-attr]
                path="prompt-intel/production", mount_point="secret"
            )
            self._kv_cache = resp["data"]["data"]
            self._kv_fetched_at = now
            logger.debug("Vault: KV cache refreshed (%d keys)", len(self._kv_cache))
        except Exception as exc:
            logger.warning("Vault: KV refresh failed (%s) -- using cached/env values", exc)

    @property
    def using_vault(self) -> bool:
        return self._vault is not None


# ── Module-level singleton ───────────────────────────────────────

_cfg: Optional[SecureConfig] = None


def get_secure_config() -> SecureConfig:
    global _cfg
    if _cfg is None:
        _cfg = SecureConfig()
        if _cfg.using_vault:
            logger.info("SecureConfig: Vault backend active -- dynamic credentials enabled")
        else:
            logger.warning(
                "SecureConfig: Vault not available -- using environment variables. "
                "Set VAULT_ADDR in production."
            )
    return _cfg


# ── Startup security validation ──────────────────────────────────
_KNOWN_PLACEHOLDER_SECRETS = {
    "your_secret_key_here",
    "change_me",
    "changeme",
    "secret",
    "secret_key",
    "replace_me",
    "todo",
    "xxxxx",
    "replace_with_sentry_dsn",
    "https://changeme@sentry.io/project_id",
    "https://your_sentry_key@sentry.io/your_project_id",
}


def validate_startup_secrets() -> None:
    """
    Fail-fast check for placeholder secret values.
    Call this from the application startup event.

    F-19: A placeholder SECRET_KEY (e.g., 'your_secret_key_here') is a
    well-known value that attackers will try first. This check prevents
    the application from starting with an unsafe default.

    F-17: AUDIT_LOG_HMAC_SECRET must be distinct from SECRET_KEY (key
    separation principle). Using the same key for signing requests and
    signing audit logs allows an attacker who recovers one context to
    compromise the other.
    """
    secret_key = os.getenv("SECRET_KEY", "")
    audit_key  = os.getenv("AUDIT_LOG_HMAC_SECRET", "")
    env        = os.getenv("ENV", "development").lower()

    errors: list[str] = []

    # F-19: Reject placeholder values
    if not secret_key:
        errors.append("SECRET_KEY is empty — generate with: python -c \"import secrets; print(secrets.token_hex(32))\"")
    elif secret_key.lower().strip() in _KNOWN_PLACEHOLDER_SECRETS:
        errors.append(
            f"SECRET_KEY appears to be a placeholder ({secret_key!r}). "
            "Generate a real key: python -c \"import secrets; print(secrets.token_hex(32))\""
        )
    elif len(secret_key) < 32:
        errors.append(f"SECRET_KEY is too short ({len(secret_key)} chars). Minimum 32 characters required.")

    # F-17: Require a separate AUDIT_LOG_HMAC_SECRET (key separation)
    if not audit_key:
        errors.append("AUDIT_LOG_HMAC_SECRET is empty — generate a separate key for audit log integrity.")
    elif audit_key == secret_key:
        errors.append(
            "AUDIT_LOG_HMAC_SECRET must be different from SECRET_KEY. "
            "Using the same key violates the key-separation principle (F-17)."
        )

    # Payment gateway key validation (HIGH-8)
    # Razorpay: must be a live key in production; staging can use test keys
    razorpay_key = os.getenv("RAZORPAY_KEY_ID", "").strip()
    if not razorpay_key or razorpay_key in ("rzp_test_dummy", ""):
        errors.append(
            "RAZORPAY_KEY_ID is not set or is using the dummy/test placeholder. "
            "Set a valid Razorpay key (live keys start with 'rzp_live_', test keys start with 'rzp_test_')."
        )
    elif env in ("production", "prod") and not razorpay_key.startswith("rzp_live_"):
        errors.append(
            f"RAZORPAY_KEY_ID appears to be a TEST key ({razorpay_key[:12]}...) in a production environment. "
            "Use a live key (rzp_live_...) for production."
        )
    elif env == "staging":
        # Staging: accept test keys (rzp_test_) or live keys (rzp_live_), but reject placeholders
        if not (razorpay_key.startswith("rzp_live_") or razorpay_key.startswith("rzp_test_")):
            errors.append(
                f"RAZORPAY_KEY_ID in staging must be either a live key (rzp_live_...) or test key (rzp_test_...), "
                f"not a placeholder value ({razorpay_key[:20] if len(razorpay_key) > 20 else razorpay_key}...)."
            )

    # Stripe: secret key must be set and not a test key in production; staging can use test keys
    stripe_key = os.getenv("STRIPE_SECRET_KEY", "").strip()
    if not stripe_key:
        errors.append(
            "STRIPE_SECRET_KEY is not set. "
            "Set a valid Stripe secret key (live keys start with 'sk_live_', test keys start with 'sk_test_')."
        )
    elif env in ("production", "prod") and stripe_key.startswith("sk_test_"):
        errors.append(
            f"STRIPE_SECRET_KEY is a TEST key in a production environment. "
            "Use a live key (sk_live_...) for production."
        )
    elif env == "staging":
        # Staging: accept test keys (sk_test_) or live keys (sk_live_), but reject placeholders
        if not (stripe_key.startswith("sk_live_") or stripe_key.startswith("sk_test_")):
            errors.append(
                f"STRIPE_SECRET_KEY in staging must be either a live key (sk_live_...) or test key (sk_test_...), "
                f"not a placeholder value."
            )

    # Sentry DSN validation
    sentry_dsn = os.getenv("SENTRY_DSN", "").strip()
    if env in ("production", "prod", "staging"):
        if not sentry_dsn:
            errors.append(
                "SENTRY_DSN is not set. Error tracking is required in production/staging environments."
            )
        elif sentry_dsn.lower() in _KNOWN_PLACEHOLDER_SECRETS or "changeme" in sentry_dsn.lower() or "your_project_id" in sentry_dsn.lower():
            errors.append(
                f"SENTRY_DSN appears to be a placeholder ({sentry_dsn!r}). Set a valid Sentry DSN."
            )
    else:
        if sentry_dsn and (sentry_dsn.lower() in _KNOWN_PLACEHOLDER_SECRETS or "changeme" in sentry_dsn.lower() or "your_project_id" in sentry_dsn.lower()):
            logger.warning("[non-prod] SENTRY_DSN is using a placeholder value: %s", sentry_dsn)


    if errors:
        for err in errors:
            logger.critical("STARTUP_SECRET_VALIDATION_FAILED: %s", err)
        if env in ("production", "prod", "staging"):
            raise RuntimeError(
                "Application startup blocked due to insecure secret configuration:\n"
                + "\n".join(f"  - {e}" for e in errors)
            )
        else:
            for err in errors:
                logger.warning("[non-prod] secret validation warning: %s", err)


