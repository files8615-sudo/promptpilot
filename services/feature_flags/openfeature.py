"""
services/feature_flags/openfeature.py
========================================
LT-12: OpenFeature-compatible feature flag provider.

Why OpenFeature?
----------------
The current codebase uses raw os.getenv("ENABLE_XYZ") scattered across 30+
files. This approach has critical operational gaps:
  - No runtime toggle — requires redeployment to change a flag
  - No targeting — cannot enable a flag for 10% of users or a specific tenant
  - No audit trail — no record of who changed a flag and when
  - No SDK standardization — every service re-implements its own pattern

OpenFeature (openfeature.dev) is the CNCF standard for feature flagging.
This implementation provides:
  - OpenFeature-compatible evaluation API
  - Multi-provider backend: env vars (default) + Redis (live toggle)
  - Per-user and per-tenant targeting context
  - No external SaaS dependency required to start
  - Plug-in LaunchDarkly or Flagsmith later by swapping the provider

Usage
-----
    from services.feature_flags.openfeature import get_flag, FlagContext

    # Simple boolean flag
    enabled = await get_flag("semantic_cache_enabled", default=True)

    # With user targeting context
    ctx = FlagContext(user_id=42, plan="pro", tenant_id="org-123")
    beta = await get_flag("beta_v3_analysis", default=False, context=ctx)
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)

# ── Flag definitions ──────────────────────────────────────────────────────────
# List all feature flags here with their defaults. This acts as the registry
# so engineers know every flag in the system.

FLAG_REGISTRY: dict[str, dict] = {
    "semantic_cache_enabled": {
        "default":     True,
        "env":         "ENABLE_SEMANTIC_CACHE",
        "description": "Enable Redis semantic cache for prompt deduplication",
    },
    "tail_latency_hedge": {
        "default":     True,
        "env":         "ENABLE_TAIL_LATENCY_HEDGE",
        "description": "Enable speculative hedging for P99 latency reduction",
    },
    "openai_enhancer": {
        "default":     False,
        "env":         "ENABLE_OPENAI_ENHANCER",
        "description": "Run OpenAI as a secondary enhancer pass on top of Groq output",
    },
    "ollama_provider": {
        "default":     False,
        "env":         "OLLAMA_ENABLED",
        "description": "Allow routing to self-hosted Ollama instances (BYOK plan)",
    },
    "loadtest_bypass": {
        "default":     False,
        "env":         "ENABLE_LOADTEST_BYPASS",
        "description": "Allow synthetic load test tokens to bypass auth (DEV ONLY)",
    },
    "beta_v3_analysis": {
        "default":     False,
        "env":         "ENABLE_BETA_V3",
        "description": "Enable V3 autonomy analysis engine for beta users",
    },
    "gdpr_deletion_enabled": {
        "default":     True,
        "env":         "GDPR_DELETION_ENABLED",
        "description": "Enable /api/gdpr/me/delete endpoint",
    },
    "prompt_versioning": {
        "default":     True,
        "env":         "PROMPT_VERSIONING_ENABLED",
        "description": "Enable prompt template versioning and diff API",
    },
    "marketplace_enabled": {
        "default":     False,
        "env":         "MARKETPLACE_ENABLED",
        "description": "Enable prompt template marketplace (LT-9)",
    },
}


# ── Evaluation context ────────────────────────────────────────────────────────

@dataclass
class FlagContext:
    """
    OpenFeature-compatible evaluation context.
    Used for targeting rules (e.g., enable for Pro users, specific tenants).
    """
    user_id:    Optional[int]    = None
    plan:       Optional[str]    = None
    tenant_id:  Optional[str]    = None
    email:      Optional[str]    = None
    attributes: dict[str, Any]   = field(default_factory=dict)


# ── Providers ─────────────────────────────────────────────────────────────────

class EnvVarProvider:
    """
    Reads flags from environment variables.
    Used as the base provider and fallback when Redis is unavailable.
    """
    def evaluate(self, flag_key: str, default: bool, context: Optional[FlagContext] = None) -> bool:
        definition = FLAG_REGISTRY.get(flag_key)
        if definition is None:
            logger.warning("feature_flag: unknown flag %r; returning default=%s", flag_key, default)
            return default

        env_key = definition.get("env")
        if env_key is None:
            return definition.get("default", default)

        raw = os.getenv(env_key, "").strip().lower()
        if raw in ("1", "true", "yes"):
            return True
        elif raw in ("0", "false", "no"):
            return False
        else:
            return definition.get("default", default)


class RedisOverrideProvider:
    """
    Allows runtime flag overrides stored in Redis.
    Key pattern: feature_flag:{flag_key}
    Value: "1" (enabled) | "0" (disabled)

    Overrides fall through to EnvVarProvider if the key doesn't exist.
    This enables live toggle without redeployment.

    Set a flag live:  redis-cli SET feature_flag:beta_v3_analysis 1
    Clear an override: redis-cli DEL feature_flag:beta_v3_analysis
    """
    def __init__(self):
        self._env = EnvVarProvider()

    def _redis(self):
        try:
            from shared_state import get_cache_redis_client
            return get_cache_redis_client()
        except Exception:
            return None

    def evaluate(self, flag_key: str, default: bool, context: Optional[FlagContext] = None) -> bool:
        r = self._redis()
        if r is not None:
            try:
                raw = r.get(f"feature_flag:{flag_key}")
                if raw is not None:
                    val = raw.decode() if isinstance(raw, bytes) else str(raw)
                    if val.strip() in ("1", "true", "yes"):
                        return True
                    elif val.strip() in ("0", "false", "no"):
                        return False
            except Exception as exc:
                logger.debug("RedisOverrideProvider: Redis error on flag %s: %s", flag_key, exc)
        # Fall through to env var provider
        return self._env.evaluate(flag_key, default, context)


# ── Singleton provider ────────────────────────────────────────────────────────

_provider: Optional[RedisOverrideProvider] = None


def _get_provider() -> RedisOverrideProvider:
    global _provider
    if _provider is None:
        _provider = RedisOverrideProvider()
    return _provider


# ── Public API ────────────────────────────────────────────────────────────────

async def get_flag(
    flag_key: str,
    default: bool = False,
    context: Optional[FlagContext] = None,
) -> bool:
    """
    Evaluate a feature flag asynchronously.

    Resolution order:
    1. Redis override (live toggle)
    2. Environment variable (env-based config)
    3. FLAG_REGISTRY default
    4. `default` argument

    Parameters
    ----------
    flag_key: Key from FLAG_REGISTRY (e.g. "semantic_cache_enabled")
    default:  Fallback if flag is not in registry and no env var is set
    context:  Optional targeting context (user_id, plan, tenant_id)
    """
    return _get_provider().evaluate(flag_key, default, context)


def get_flag_sync(flag_key: str, default: bool = False, context: Optional[FlagContext] = None) -> bool:
    """Synchronous version for use in non-async code paths (middleware, startup)."""
    return _get_provider().evaluate(flag_key, default, context)


def list_flags() -> dict[str, Any]:
    """Return the full flag registry with current resolved values for /admin/flags endpoint."""
    env_provider = EnvVarProvider()
    return {
        key: {
            **defn,
            "current_value": env_provider.evaluate(key, defn.get("default", False)),
        }
        for key, defn in FLAG_REGISTRY.items()
    }
