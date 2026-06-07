"""Tenant namespace helpers and safe tenant labeling.

Provides utilities to build tenant-scoped Redis keys, safe telemetry labels
and basic helpers used across the platform to enforce namespace isolation.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from typing import Optional

# Use an application-wide namespace salt to avoid leaking raw tenant ids in storage keys
_NAMESPACE_SALT = os.getenv("TENANT_NAMESPACE_SALT", "default-salt")


def tenant_prefix(tenant_id: Optional[str]) -> str:
    """Return a stable tenant prefix for keys. Use 'global' for None/empty."""
    if not tenant_id:
        return "tenant:global"
    # HMAC the tenant id with salt to avoid storing raw tenant ids in Redis keys
    digest = hmac.new(_NAMESPACE_SALT.encode(), tenant_id.encode(), hashlib.sha256).hexdigest()[0:16]
    return f"tenant:{digest}"


def namespaced_key(tenant_id: Optional[str], key: str) -> str:
    """Compose a namespaced Redis key for the tenant.

    Example: namespaced_key('acme', 'queue:prompt_jobs:part0') ->
             'tenant:<hmac>:queue:prompt_jobs:part0'
    """
    return f"{tenant_prefix(tenant_id)}:{key}"


def safe_tenant_label(tenant_id: Optional[str]) -> str:
    """Produce a low-cardinality safe label for telemetry/metrics.

    We return a short hash prefix or 'global' to avoid exposing PII and
    to keep Prometheus label cardinality reasonable.
    """
    if not tenant_id:
        return "global"
    return hashlib.sha1(tenant_id.encode()).hexdigest()[:8]
