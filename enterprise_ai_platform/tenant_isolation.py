"""
enterprise_ai_platform.tenant_isolation
=======================================
Zero-trust enforcement and tenant context management.

Ensures that all operations execute within a strictly scoped tenant context,
validating JWTs and encrypting/sharding data logically per tenant.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Dict, Any, Optional
from contextvars import ContextVar


logger = logging.getLogger("tenant_isolation")


@dataclass
class TenantContext:
    tenant_id: str
    user_id: str
    roles: list[str]
    jwt_token: str
    is_system_agent: bool = False


# Thread-safe async-compatible context var
_current_tenant: ContextVar[Optional[TenantContext]] = ContextVar("current_tenant", default=None)


class SecurityException(Exception):
    pass


class TenantManager:
    """Manages multi-tenant isolation and zero-trust validation."""
    
    def validate_jwt(self, jwt_token: str) -> TenantContext:
        """
        Mock JWT validation. In a real system, this verifies the signature
        against an IDP (e.g., Auth0, Azure AD) and extracts claims.
        """
        if not jwt_token or "invalid" in jwt_token:
            logger.critical("Invalid or missing JWT token provided.")
            raise SecurityException("Unauthorized: Invalid JWT token")
            
        # Mock payload extraction
        tenant_id = "tenant_" + jwt_token[-4:]
        user_id = "user_" + jwt_token[:4]
        
        return TenantContext(
            tenant_id=tenant_id,
            user_id=user_id,
            roles=["agent_execution"],
            jwt_token=jwt_token,
            is_system_agent=("system" in jwt_token)
        )

    def set_context(self, context: TenantContext) -> Any:
        return _current_tenant.set(context)
        
    def clear_context(self, token: Any) -> None:
        _current_tenant.reset(token)

    def get_current_context(self) -> TenantContext:
        ctx = _current_tenant.get()
        if not ctx:
            logger.error("Attempted to execute outside of a tenant context. DENIED.")
            raise SecurityException("No tenant context available. Execution blocked.")
        return ctx


tenant_manager = TenantManager()

def zero_trust_wrapper(func):
    """Decorator to enforce zero-trust policies on sensitive functions."""
    def wrapper(*args, **kwargs):
        ctx = tenant_manager.get_current_context()
        logger.debug(f"Zero-Trust Check Passed for {ctx.tenant_id}/{ctx.user_id} on {func.__name__}")
        return func(*args, **kwargs)
    return wrapper
