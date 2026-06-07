"""
Tenancy Invariant Guard -- v1.0
Enforces compile-time/runtime boundaries ensuring that no database operations or provider gateway
calls can ever be executed unless an active request tenant context is bound to the task context.
"""
from __future__ import annotations

import contextvars
import logging

logger = logging.getLogger(__name__)

# Task-scoped thread-safe ContextVar to hold active tenant_id
active_tenant_context = contextvars.ContextVar("active_tenant_context", default=None)

class TenancyInvariantViolated(RuntimeError):
    """Raised when an enterprise execution or DB operation is executed without active tenant context."""
    pass

class TenancyGuard:
    """
    Enforces non-bypassable multi-tenant isolation at the data access and provider execution levels.
    """

    @classmethod
    def set_active_tenant(cls, tenant_id: str | None) -> contextvars.Token:
        """Bind tenant_id to the current async task context."""
        logger.debug("tenancy_guard: Set active tenant to %s", tenant_id)
        return active_tenant_context.set(tenant_id)

    @classmethod
    def clear_active_tenant(cls, token: contextvars.Token) -> None:
        """Restore previous tenant context state."""
        active_tenant_context.reset(token)

    @classmethod
    def get_active_tenant(cls) -> str | None:
        """Retrieve the currently bound tenant_id."""
        return active_tenant_context.get()

    @classmethod
    def enforce_active_context(cls, label: str = "operation") -> str:
        """
        Asserts that a tenant_id is currently bound to the task context.
        Raises TenancyInvariantViolated if context is missing or empty.
        """
        tenant_id = active_tenant_context.get()
        if not tenant_id:
            # Check if this is an internal bypass or service call
            # We allow "system-internal" explicitly for background tasks or safe workers.
            logger.critical(
                "TENANCY_INVARIANT_VIOLATION: Attempted %s without active tenant context!",
                label
            )
            raise TenancyInvariantViolated(
                f"Tenancy violation: Attempted {label} without active tenant context. "
                "All hot-path executions require a Tenant context boundary."
            )
        return tenant_id
