from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
import logging

from services.billing.enforcement import BillingEnforcement

logger = logging.getLogger(__name__)


class BillingGateMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # Only enforce on /api/v1/models/generate routes
        if not request.url.path.startswith("/api/v1/models/generate"):
            return await call_next(request)

        org_id = request.headers.get("x-org-id")
        if not org_id:
            # org_id must be resolved from the verified JWT by upstream auth middleware.
            # If it is still missing here, reject — never allow unidentified billing.
            return JSONResponse({"detail": "Missing x-org-id"}, status_code=400)

        # Estimated cost placeholder — replace with real token-count parse when available.
        estimated_cost = 0.01

        try:
            from database.models import AsyncSessionLocal
            async with AsyncSessionLocal() as db:
                enforcer = BillingEnforcement(db)
                res = await enforcer.pre_request_check(org_id, estimated_cost)
                if not res.allowed:
                    return JSONResponse(
                        {
                            "detail": "Budget cap exceeded",
                            "status": res.status,
                            "current_spend": res.current_spend_usd,
                        },
                        status_code=402,
                    )
        except Exception as exc:
            # FAIL CLOSED: a billing enforcement error must never silently grant
            # unlimited access.  Return 503 so the client retries rather than
            # proceeding with an un-checked request.
            logger.error("BillingGateMiddleware enforcement error — blocking request: %s", exc)
            return JSONResponse(
                {"detail": "Billing service temporarily unavailable. Please retry."},
                status_code=503,
            )

        return await call_next(request)
