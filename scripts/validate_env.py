#!/usr/bin/env python3
"""
scripts/validate_env.py
========================
Standalone environment variable validator.

Usage:
    python scripts/validate_env.py [--env-file .env.local]

Exit codes:
    0 — All required variables are present and valid.
    1 — One or more required variables are missing, use placeholder values,
        fail format validation, or violate key-separation rules.

This script is intentionally dependency-light (stdlib + optional python-dotenv).
It is safe to run before any application code is imported.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import urllib.parse
from pathlib import Path
from typing import NamedTuple

# ── Optional python-dotenv ────────────────────────────────────────────────────
try:
    from dotenv import load_dotenv
    _HAS_DOTENV = True
except ImportError:
    _HAS_DOTENV = False


# ── Validation result types ───────────────────────────────────────────────────

class Finding(NamedTuple):
    level:   str   # "ERROR" | "WARNING" | "INFO"
    var:     str
    message: str


# ── Placeholder detection ─────────────────────────────────────────────────────

_PLACEHOLDER_PATTERNS: list[re.Pattern] = [
    re.compile(r"CHANGE_ME", re.IGNORECASE),
    re.compile(r"your_\w+_here", re.IGNORECASE),
    re.compile(r"^replace_", re.IGNORECASE),
    re.compile(r"<your[_\-]", re.IGNORECASE),
    re.compile(r"REPLACE_WITH_REAL", re.IGNORECASE),
    re.compile(r"sk_test_CHANGE", re.IGNORECASE),
    re.compile(r"whsec_CHANGE", re.IGNORECASE),
    re.compile(r"sk-your", re.IGNORECASE),
    re.compile(r"sk-ant-your", re.IGNORECASE),
    re.compile(r"AIza_replace", re.IGNORECASE),
    re.compile(r"rzp_test_CHANGE", re.IGNORECASE),
    re.compile(r"gsk_live_replace", re.IGNORECASE),
    re.compile(r"^your_", re.IGNORECASE),
]


def _is_placeholder(value: str) -> bool:
    return any(p.search(value) for p in _PLACEHOLDER_PATTERNS)


# ── URL validation ────────────────────────────────────────────────────────────

def _is_valid_url(value: str, required_schemes: tuple[str, ...] = ("http", "https")) -> bool:
    try:
        parsed = urllib.parse.urlparse(value)
        return parsed.scheme in required_schemes and bool(parsed.netloc)
    except Exception:
        return False


def _is_valid_db_url(value: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(value)
        return parsed.scheme in ("postgresql", "postgres", "postgresql+asyncpg", "postgresql+psycopg2") and bool(parsed.netloc)
    except Exception:
        return False


def _is_valid_redis_url(value: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(value)
        return parsed.scheme in ("redis", "rediss") and bool(parsed.netloc)
    except Exception:
        return False


# ── Core validator ────────────────────────────────────────────────────────────

class EnvValidator:
    def __init__(self) -> None:
        self.findings: list[Finding] = []

    def _get(self, var: str) -> str:
        return (os.environ.get(var) or "").strip()

    def _error(self, var: str, msg: str) -> None:
        self.findings.append(Finding("ERROR", var, msg))

    def _warn(self, var: str, msg: str) -> None:
        self.findings.append(Finding("WARNING", var, msg))

    def _info(self, var: str, msg: str) -> None:
        self.findings.append(Finding("INFO", var, msg))

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _require(self, var: str, min_len: int = 1) -> str:
        """Assert var is present and not a placeholder. Returns the value."""
        val = self._get(var)
        if not val:
            self._error(var, f"Required variable is missing or empty.")
            return ""
        if _is_placeholder(val):
            self._error(var, f"Value appears to be a placeholder: {val[:40]!r}")
            return ""
        if len(val) < min_len:
            self._error(var, f"Value too short: {len(val)} chars (minimum {min_len}).")
            return ""
        return val

    def _require_secret(self, var: str, min_len: int = 32) -> str:
        return self._require(var, min_len=min_len)

    def _optional(self, var: str) -> str:
        val = self._get(var)
        if val and _is_placeholder(val):
            self._warn(var, f"Value appears to be a placeholder: {val[:40]!r}")
        return val

    # ── Validation groups ─────────────────────────────────────────────────────

    def validate_app(self) -> None:
        env = self._get("ENV") or self._get("APP_ENV") or "development"
        if env not in ("production", "staging", "development", "test"):
            self._warn("ENV", f"Unexpected value {env!r}. Expected: production|staging|development|test")
        self._info("ENV", f"Running as ENV={env!r}")

    def validate_database(self) -> None:
        db_url = self._require("DATABASE_URL")
        if db_url and not _is_placeholder(db_url):
            if not _is_valid_db_url(db_url):
                self._error("DATABASE_URL", f"Not a valid PostgreSQL URL. Got scheme: {db_url.split(':')[0]!r}")
            env = self._get("ENV") or self._get("APP_ENV") or ""
            if env == "production" and ("localhost" in db_url or "127.0.0.1" in db_url):
                self._error("DATABASE_URL", "Points to localhost — this is a production environment!")
            if "sqlite" in db_url.lower():
                self._error("DATABASE_URL", "SQLite is not supported in production.")

        # Read replica (optional)
        ro_url = self._optional("DATABASE_READONLY_URL")
        if ro_url and not _is_placeholder(ro_url) and not _is_valid_db_url(ro_url):
            self._warn("DATABASE_READONLY_URL", "Not a valid PostgreSQL URL.")

    def validate_redis(self) -> None:
        for var in ("REDIS_URL", "REDIS_QUEUE_URL", "REDIS_CACHE_URL"):
            val = self._optional(var)
            if var == "REDIS_URL":
                val = self._require("REDIS_URL")
            if val and not _is_placeholder(val) and not _is_valid_redis_url(val):
                self._error(var, f"Not a valid Redis URL (redis:// or rediss://). Got: {val[:40]!r}")

    def validate_secrets(self) -> None:
        secret_key  = self._require_secret("SECRET_KEY", min_len=32)
        audit_hmac  = self._require_secret("AUDIT_LOG_HMAC_SECRET", min_len=32)
        cap_broker  = self._require_secret("CAPABILITY_BROKER_SECRET", min_len=32)
        sem_cache   = self._require_secret("SEM_CACHE_HMAC_SECRET", min_len=32)
        req_signing = self._require_secret("REQUEST_SIGNING_SECRET", min_len=32)
        svc_hmac    = self._require_secret("INTERNAL_SERVICE_HMAC_SECRET", min_len=32)
        aegis       = self._require_secret("AEGIS_MASTER_KEY", min_len=32)

        # Key-separation: AUDIT_LOG_HMAC_SECRET must not equal SECRET_KEY
        if secret_key and audit_hmac and secret_key == audit_hmac:
            self._error(
                "AUDIT_LOG_HMAC_SECRET",
                "Must be DIFFERENT from SECRET_KEY (key-separation requirement). "
                "Generate independently with: python -c \"import secrets; print(secrets.token_hex(32))\""
            )

        # All critical secrets must be distinct
        all_secrets = {
            "SECRET_KEY": secret_key,
            "AUDIT_LOG_HMAC_SECRET": audit_hmac,
            "CAPABILITY_BROKER_SECRET": cap_broker,
            "SEM_CACHE_HMAC_SECRET": sem_cache,
            "REQUEST_SIGNING_SECRET": req_signing,
            "INTERNAL_SERVICE_HMAC_SECRET": svc_hmac,
            "AEGIS_MASTER_KEY": aegis,
        }
        seen: dict[str, str] = {}
        for k, v in all_secrets.items():
            if not v:
                continue
            if v in seen:
                self._error(k, f"Value is identical to {seen[v]}. Each secret must be unique (key separation).")
            else:
                seen[v] = k

    def validate_supabase(self) -> None:
        url = self._require("SUPABASE_URL")
        if url and not _is_placeholder(url):
            if not _is_valid_url(url):
                self._error("SUPABASE_URL", f"Not a valid HTTPS URL: {url[:60]!r}")
            elif not url.endswith(".supabase.co") and "localhost" not in url:
                self._warn("SUPABASE_URL", f"Unexpected Supabase domain: {url!r}")

        anon_key  = self._require("SUPABASE_ANON_KEY", min_len=20)
        jwt_secret = self._require_secret("SUPABASE_JWT_SECRET", min_len=32)

        # Consistency: anon key and JWT secret should not be identical
        if anon_key and jwt_secret and anon_key == jwt_secret:
            self._error("SUPABASE_JWT_SECRET", "Must not be equal to SUPABASE_ANON_KEY.")

    def validate_jwt(self) -> None:
        env = self._get("ENV") or self._get("APP_ENV") or "development"
        jwt_pem = self._get("JWT_PUBLIC_KEY_PEM")
        if env == "production":
            if not jwt_pem:
                self._error("JWT_PUBLIC_KEY_PEM", "Required in production — set to a real RSA public key PEM.")
            elif _is_placeholder(jwt_pem) or "mock" in jwt_pem.lower() or "placeholder" in jwt_pem.lower():
                self._error("JWT_PUBLIC_KEY_PEM", "Contains placeholder/mock value. Must be a real RSA public key PEM.")
        else:
            if not jwt_pem:
                self._warn("JWT_PUBLIC_KEY_PEM", "Not set — will cause startup error if ENV=production is used.")

    def validate_llm_providers(self) -> None:
        """Warn on missing LLM keys; error if ALL are absent."""
        provider_keys = {
            "openai":    "OPENAI_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
            "gemini":    "GEMINI_API_KEY",
            "groq":      "GROQ_API_KEY",
        }
        configured_count = 0
        for provider, var in provider_keys.items():
            val = self._get(var)
            if not val or _is_placeholder(val) or len(val) < 8:
                self._warn(var, f"{provider.upper()} provider key not configured — provider will be disabled at startup.")
            else:
                configured_count += 1
                self._info(var, f"{provider.upper()} key present ({len(val)} chars).")

        if configured_count == 0:
            self._error(
                "LLM_PROVIDERS",
                "No LLM provider keys found. The service will refuse to start. "
                "Set at least one of: OPENAI_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY, "
                "or GROQ_API_KEY."
            )

    def validate_optional_services(self) -> None:
        # Stripe
        stripe_key = self._get("STRIPE_SECRET_KEY")
        if stripe_key and not _is_placeholder(stripe_key):
            if not stripe_key.startswith(("sk_live_", "sk_test_")):
                self._warn("STRIPE_SECRET_KEY", "Does not start with sk_live_ or sk_test_.")
            stripe_wh = self._get("STRIPE_WEBHOOK_SECRET")
            if not stripe_wh or _is_placeholder(stripe_wh):
                self._warn("STRIPE_WEBHOOK_SECRET", "STRIPE_SECRET_KEY is set but STRIPE_WEBHOOK_SECRET is missing.")
        else:
            self._info("STRIPE_SECRET_KEY", "Stripe not configured — payment processing will be disabled.")

        # Razorpay
        rzp_key = self._get("RAZORPAY_KEY_ID")
        if rzp_key and not _is_placeholder(rzp_key):
            if not rzp_key.startswith("rzp_"):
                self._warn("RAZORPAY_KEY_ID", "Does not start with rzp_.")
            rzp_secret = self._get("RAZORPAY_KEY_SECRET")
            if not rzp_secret or _is_placeholder(rzp_secret):
                self._warn("RAZORPAY_KEY_SECRET", "RAZORPAY_KEY_ID is set but RAZORPAY_KEY_SECRET is missing.")
        else:
            self._info("RAZORPAY_KEY_ID", "Razorpay not configured — INR payments will be disabled.")

        # Sentry
        sentry_dsn = self._get("SENTRY_DSN")
        if sentry_dsn and _is_placeholder(sentry_dsn):
            self._warn("SENTRY_DSN", "Placeholder value — error tracking is disabled.")
        elif not sentry_dsn:
            self._info("SENTRY_DSN", "Not configured — Sentry error tracking disabled.")

    def validate_observability(self) -> None:
        otlp = self._get("OTEL_EXPORTER_OTLP_ENDPOINT")
        if otlp and not _is_placeholder(otlp):
            if not _is_valid_url(otlp, required_schemes=("http", "https", "grpc")):
                self._warn("OTEL_EXPORTER_OTLP_ENDPOINT", f"Not a valid URL: {otlp!r}")
        else:
            self._info("OTEL_EXPORTER_OTLP_ENDPOINT", "Not configured — traces will not be exported via OTLP.")

    def validate_urls(self) -> None:
        """Validate all URL-type environment variables."""
        url_vars = {
            "OLLAMA_BASE_URL": ("http", "https"),
            "VAULT_ADDR":      ("http", "https"),
        }
        for var, schemes in url_vars.items():
            val = self._get(var)
            if val and not _is_placeholder(val) and not _is_valid_url(val, required_schemes=schemes):
                self._warn(var, f"Not a valid URL with scheme {schemes}: {val[:60]!r}")

    def run(self) -> bool:
        """Execute all validations. Returns True if no ERRORs found."""
        self.validate_app()
        self.validate_database()
        self.validate_redis()
        self.validate_secrets()
        self.validate_supabase()
        self.validate_jwt()
        self.validate_llm_providers()
        self.validate_optional_services()
        self.validate_observability()
        self.validate_urls()
        return not any(f.level == "ERROR" for f in self.findings)


# ── CLI entry point ───────────────────────────────────────────────────────────

_COLORS = {
    "ERROR":   "\033[91m",  # red
    "WARNING": "\033[93m",  # yellow
    "INFO":    "\033[92m",  # green
    "RESET":   "\033[0m",
}


def _colored(level: str, text: str, use_color: bool) -> str:
    if not use_color:
        return text
    return f"{_COLORS.get(level, '')}{text}{_COLORS['RESET']}"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate environment variables before deployment.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--env-file",
        default=None,
        help="Path to a .env file to load before validation (default: auto-detect .env.local, .env).",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable colored output.",
    )
    parser.add_argument(
        "--show-info",
        action="store_true",
        help="Also print INFO-level findings (usually suppressed).",
    )
    args = parser.parse_args()

    use_color = not args.no_color and sys.stdout.isatty()

    # Load .env file
    env_file_loaded = None
    if _HAS_DOTENV:
        if args.env_file:
            candidates = [Path(args.env_file)]
        else:
            candidates = [
                Path(".env.local"),
                Path(".env.production.local"),
                Path(".env.staging.local"),
                Path(".env"),
            ]
        for candidate in candidates:
            if candidate.exists():
                load_dotenv(candidate, override=False)
                env_file_loaded = str(candidate)
                break
    else:
        if args.env_file:
            print(
                "WARNING: python-dotenv is not installed. --env-file was ignored. "
                "Install with: pip install python-dotenv",
                file=sys.stderr,
            )

    print()
    print("=" * 65)
    print("  Environment Variable Validation")
    if env_file_loaded:
        print(f"  Loaded: {env_file_loaded}")
    else:
        print("  Source: current environment (no .env file found/loaded)")
    print("=" * 65)
    print()

    validator = EnvValidator()
    passed = validator.run()

    errors   = [f for f in validator.findings if f.level == "ERROR"]
    warnings = [f for f in validator.findings if f.level == "WARNING"]
    infos    = [f for f in validator.findings if f.level == "INFO"]

    for finding in validator.findings:
        if finding.level == "INFO" and not args.show_info:
            continue
        prefix = _colored(finding.level, f"[{finding.level:<7}]", use_color)
        print(f"  {prefix}  {finding.var}")
        print(f"           {finding.message}")
        print()

    print("─" * 65)
    summary_parts = [
        _colored("ERROR",   f"{len(errors)} error(s)",   use_color),
        _colored("WARNING", f"{len(warnings)} warning(s)", use_color),
        _colored("INFO",    f"{len(infos)} info(s)",     use_color),
    ]
    print(f"  Result: {' | '.join(summary_parts)}")
    print("─" * 65)

    if passed:
        print(_colored("INFO", "\n  PASSED: All required environment variables are valid.\n", use_color))
        sys.exit(0)
    else:
        print(_colored("ERROR", "\n  FAILED: Fix the errors above before deploying.\n", use_color))
        sys.exit(1)


if __name__ == "__main__":
    main()
