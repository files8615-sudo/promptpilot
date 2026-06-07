from __future__ import annotations

import logging
from typing import Optional

from fastapi import Request, HTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from auth import get_tenant_from_request
from middleware.zero_trust_auth import _is_public_path

logger = logging.getLogger(__name__)


class TenantRBACMiddleware(BaseHTTPMiddleware):
    """Middleware that enforces tenant-aware RBAC and prevents cross-tenant requests.

    Behavior:
    - Verifies Authorization header or API key to resolve a server-verified tenant.
    - Rejects requests where a client-supplied `X-Tenant-ID` header is present but does
      not match the verified tenant.
    - Attaches `request.state.tenant_id` for downstream handlers to use.
    """

    async def dispatch(self, request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)


        auth_ctx = getattr(request.state, "auth", None)
        if getattr(auth_ctx, "is_service_call", False):
            return await call_next(request)

        auth = request.headers.get("authorization")
        api_key = request.headers.get("x-api-key")
        client_tenant = request.headers.get("x-tenant-id")

        verified = None
        if auth_ctx and (auth_ctx.tenant_id or auth_ctx.user_id):
            verified = auth_ctx.tenant_id or auth_ctx.user_id
        else:
            verified = await get_tenant_from_request(authorization_header=auth, api_key=api_key)

        if verified is None:
            # If client provided a tenant header but we can't verify, reject.
            if client_tenant:
                raise HTTPException(status_code=403, detail="Unverified tenant header")
            # If the path is not public, we should not allow anonymous access to bleed through
            if not _is_public_path(request.url.path):
                raise HTTPException(status_code=401, detail="Authentication required for tenant context")
            # Else allow anonymous global access (legacy) for public paths — but set tenant to None
            request.state.tenant_id = None
            return await call_next(request)

        # Enforce that the verified tenant must match any client-supplied tenant
        if client_tenant and str(client_tenant) != str(verified):
            logger.warning("Tenant mismatch: client=%s verified=%s", client_tenant, verified)
            raise HTTPException(status_code=403, detail="Tenant mismatch")

        # Attach tenant to request.state for downstream usage
        request.state.tenant_id = verified
        return await call_next(request)
