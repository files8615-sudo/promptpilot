from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp
from fastapi import Request
import time
import logging

from services.trace_context import TraceContext, extract_from_headers, set_user_id, set_tenant_id
from telemetry import setup_otel, start_span, get_tracer_available
from metrics import observe_request_duration

logger = logging.getLogger(__name__)


class TracingMiddleware(BaseHTTPMiddleware):
    """Start a root tracing span for every incoming HTTP request and record durations."""

    def __init__(self, app: ASGIApp):
        super().__init__(app)
        # initialize OTEL if available
        try:
            setup_otel("agent_promte")
        except Exception as _otel_err:
            logger.warning(
                "OTel setup failed or not available -- distributed tracing DISABLED. "
                "alert=otel_init_failure error=%s",
                _otel_err,
            )

    async def dispatch(self, request: Request, call_next):
        start = time.perf_counter()
        trace_id = extract_from_headers(request.headers)
        user_id = request.headers.get("x-user-id") or request.headers.get("x-uid")
        tenant_id = getattr(request.state, "tenant_id", None)

        async with TraceContext(trace_id=trace_id, user_id=user_id or "unknown", tenant_id=tenant_id or "unknown"):
            span_name = f"HTTP {request.method} {request.url.path}"
            # Start an OTEL span when available
            with start_span(span_name, http_method=request.method, http_path=request.url.path, tenant=tenant_id or "unknown"):
                response = await call_next(request)

        duration = time.perf_counter() - start
        observe_request_duration("api", duration)

        # Ensure trace id header is returned
        try:
            response.headers["X-Trace-ID"] = trace_id
        except Exception:
            pass
        return response
