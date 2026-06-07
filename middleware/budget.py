from __future__ import annotations

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp
from typing import Optional
import logging

from services.cost_service import get_cost_service

logger = logging.getLogger(__name__)

# Routes that bypass budget enforcement (health, auth, docs, metrics)
BUDGET_EXEMPT_PATHS = {
    "/",
    "/health",
    "/health/live",
    "/ready",
    "/metrics",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/api/auth/token",
    "/api/auth/refresh",
    "/v2/jobs/",
    # Analyze-prompt is exempt here because RequestLifecycleMiddleware already
    # enforces plan limits for this path. Register BOTH the bare path and the
    # /api-prefixed path so budget enforcement never fires regardless of mount order.
    "/analyze-prompt",
    "/api/analyze-prompt",
    # Public endpoints — no auth or tenant context required
    "/api/billing/plans",
    "/billing/plans",
    "/v1/billing",
    # Public payments endpoints: health probes and gateway-signed webhooks
    "/api/payments/health",
    "/api/payments/webhook/stripe",
    "/api/payments/webhook/razorpay",
    # WebSocket endpoints handle their own auth
    "/ws/",
    "/user/erasure-verify",
    "/api/user/erasure-verify",
}

# Routes that incur cost and require explicit budget declarations
COST_INCURRING_PATHS_PREFIXES = {
    "/api/prompts/analyze",
    "/api/prompts/optimize", 
    "/api/jobs/enqueue",
    "/api/analyze/",
}


class BudgetMiddleware(BaseHTTPMiddleware):
    """Middleware to enforce per-tenant budget.

    For cost-incurring routes, clients MUST provide:
      - `x-estimated-tokens`: integer, estimated tokens this request will consume
      - `x-model`: model name being requested
    
    Rules:
      1. All authenticated routes REQUIRE tenant_id in request.state (set by TenantMiddleware)
      2. Cost-incurring routes REQUIRE x-estimated-tokens and x-model headers (fail-closed)
      3. If estimated cost would exceed budget, return 402 Payment Required
    """

    def __init__(self, app: ASGIApp):
        super().__init__(app)
        self.cost = get_cost_service()

    async def dispatch(self, request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)

        path = request.url.path
        
        # Skip budget checks for exempt paths
        if any(path.startswith(p) or path == p for p in BUDGET_EXEMPT_PATHS):
            return await call_next(request)
        
        # All non-exempt routes require tenant binding (set by TenantMiddleware)
        tenant_id = getattr(request.state, "tenant_id", None)
        user_id = getattr(request.state, "user_id", None)
        
        if not tenant_id:
            # Missing tenant_id means TenantMiddleware failed or was skipped
            logger.warning(f"BudgetMiddleware: Missing tenant_id for {request.method} {path}")
            return Response(status_code=401, content="Tenant not resolved")
        
        # For cost-incurring routes, require and validate budget headers
        is_cost_incurring = any(path.startswith(p) for p in COST_INCURRING_PATHS_PREFIXES)
        
        if is_cost_incurring:
            est_tokens_header = request.headers.get("x-estimated-tokens", "").strip()
            model = request.headers.get("x-model", "").strip()
            
            # Both headers required for cost-incurring routes
            if not est_tokens_header or not model:
                logger.warning(
                    f"BudgetMiddleware: Missing budget headers for cost route {path} "
                    f"(tokens={bool(est_tokens_header)}, model={bool(model)})"
                )
                return Response(
                    status_code=400,
                    content="Cost-incurring requests require x-estimated-tokens and x-model headers"
                )
            
            # Validate and parse tokens
            try:
                tokens = int(est_tokens_header)
                if tokens <= 0 or tokens > 1_000_000:  # Sanity bounds, 0 is invalid
                    raise ValueError(f"Token count out of range: {tokens}")
            except (ValueError, TypeError) as e:
                logger.warning(f"BudgetMiddleware: Invalid x-estimated-tokens: {est_tokens_header} - {e}")
                return Response(status_code=400, content="x-estimated-tokens must be a non-negative integer")
            
            # Estimate and enforce budget
            try:
                estimated_cost = self.cost.estimate_cost(model, tokens)
                action = await self.cost.enforce_budget(tenant_id, user_id, estimated_cost)
                
                if not action.get("allowed"):
                    logger.info(
                        f"BudgetMiddleware: Budget exceeded for tenant={tenant_id} "
                        f"estimated_cost={estimated_cost} remaining_budget={action.get('remaining_budget')}"
                    )
                    return Response(status_code=402, content="Budget exceeded")
                
                # Store budget action for downstream handlers
                request.state.budget_action = action
                
            except Exception as e:
                logger.exception(f"BudgetMiddleware: Failed to enforce budget for {path}")
                return Response(status_code=500, content="Budget enforcement failed")
        
        return await call_next(request)
