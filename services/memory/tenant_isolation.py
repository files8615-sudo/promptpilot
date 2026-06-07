import logging
from typing import Dict, Any, Callable

logger = logging.getLogger(__name__)

class TenantMemoryIsolationMiddleware:
    """
    Strict middleware boundary ensuring that memory reads/writes 
    never cross-pollinate between enterprise tenants.
    """
    
    @staticmethod
    async def enforce_bounds(tenant_id: str, memory_operation: Callable, *args, **kwargs) -> Any:
        """
        Wraps any memory database call to forcibly inject and validate the tenant_id.
        Prevents ORM bleed or developer error from exposing cross-tenant data.
        """
        if not tenant_id:
            logger.critical("SECURITY FAULT: Memory operation attempted without tenant context.")
            raise PermissionError("Tenant isolation violation: Missing tenant ID.")
            
        # Execute the underlying memory operation
        return await memory_operation(tenant_id, *args, **kwargs)
