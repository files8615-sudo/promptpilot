"""
observability/middleware.py
============================
Elite tracing middleware for FastAPI.

Middleware stack (applied top → bottom):
  1. CorrelationMiddleware    — seeds X-Correlation-ID on every request
  2. OTelRequestMiddleware    — root HTTP span + metrics recording
  3. BillingTraceMiddleware   — attaches billing context to spans
  4. WebSocketTraceMiddleware — WebSocket lifecycle span management
"""
from __future__ import annotations

import logging
import time
import uuid
from typing import Any, Callable, Optional, Set

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from observability.sdk import get_tracer, get_meter, _OTEL_CORE

logger = logging.getLogger(__name__)


def _safe_set(span: Any, key: str, value: Any) -> None:
    """Set span attribute without raising."""
    try:
        if span and hasattr(span, "set_attribute"):
            span.set_attribute(key, value)
    except Exception:
        pass


# ════════════════════════════════════════════════════════════════════════════
# 1. Correlation Middleware
# ════════════════════════════════════════════════════════════════════════════
class CorrelationMiddleware(BaseHTTPMiddleware):
    """
    Seeds every request with X-Correlation-ID and X-Trace-ID headers.
    Reads existing correlation ID from incoming headers if present.
    Injects both headers into the response.
    """

    HEADER_CORRELATION = "x-correlation-id"
    HEADER_TRACE       = "x-trace-id"
    HEADER_REQUEST     = "x-request-id"

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Use existing ID or mint a new one
        correlation_id = (
            request.headers.get(self.HEADER_CORRELATION)
            or request.headers.get(self.HEADER_REQUEST)
            or str(uuid.uuid4())
        )

        # Attach to request state for use in route handlers
        request.state.correlation_id = correlation_id

        # Get OTel trace ID if active
        trace_id = ""
        if _OTEL_CORE:
            try:
                from opentelemetry import trace
                ctx = trace.get_current_span().get_span_context()
                if ctx and ctx.trace_id:
                    trace_id = format(ctx.trace_id, "032x")
            except Exception:
                pass

        response = await call_next(request)

        # Inject IDs into response headers
        response.headers[self.HEADER_CORRELATION] = correlation_id
        if trace_id:
            response.headers[self.HEADER_TRACE] = trace_id

        return response


# ════════════════════════════════════════════════════════════════════════════
# 2. OTel Request Middleware
# ════════════════════════════════════════════════════════════════════════════
class OTelRequestMiddleware(BaseHTTPMiddleware):
    """
    Creates a root HTTP server span for each request.
    Records: method, route, status_code, latency, org_id, user_id.
    Skips health/metrics endpoints to reduce cardinality.
    """

    SKIP_PATHS: frozenset = frozenset({
        "/health", "/healthz", "/ready", "/metrics",
        "/api/telemetry/health", "/favicon.ico",
    })

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        path = request.url.path

        # Skip noisy endpoints
        if path in self.SKIP_PATHS:
            return await call_next(request)

        tracer = get_tracer()
        meter  = get_meter()
        start  = time.perf_counter()

        # Extract W3C trace context from incoming headers
        parent_ctx = None
        if _OTEL_CORE:
            try:
                from opentelemetry.propagate import extract
                parent_ctx = extract(dict(request.headers))
            except Exception:
                pass

        span_name = f"{request.method} {path}"

        try:
            from opentelemetry.trace import SpanKind, StatusCode
            _kind = SpanKind.SERVER
        except ImportError:
            _kind = None

        with tracer.start_as_current_span(
            span_name,
            kind=_kind,
            context=parent_ctx,
        ) as span:
            # Standard HTTP semantic conventions
            _safe_set(span, "http.method",        request.method)
            _safe_set(span, "http.route",         path)
            _safe_set(span, "http.url",           str(request.url))
            _safe_set(span, "http.host",          request.headers.get("host", ""))
            _safe_set(span, "http.user_agent",    request.headers.get("user-agent", "")[:256])
            _safe_set(span, "http.scheme",        request.url.scheme)

            # Correlation
            corr_id = getattr(request.state, "correlation_id", "")
            _safe_set(span, "correlation_id", corr_id)

            route_template = path
            try:
                response = await call_next(request)
            except Exception as exc:
                if _OTEL_CORE:
                    try:
                        from opentelemetry.trace import StatusCode as SC
                        span.set_status(SC.ERROR, str(exc))
                        span.record_exception(exc)
                    except Exception:
                        pass
                raise
            finally:
                latency = round((time.perf_counter() - start) * 1000, 2)
                _safe_set(span, "http.latency_ms", latency)

            status = response.status_code
            _safe_set(span, "http.status_code", status)

            if _OTEL_CORE:
                try:
                    from opentelemetry.trace import StatusCode as SC
                    if status >= 500:
                        span.set_status(SC.ERROR, f"HTTP {status}")
                    else:
                        span.set_status(SC.OK)
                except Exception:
                    pass

            # Try to get matched route template to avoid cardinality explosion
            if "route" in request.scope:
                route_template = request.scope["route"].path

            # Update route on span with the template instead of raw path
            _safe_set(span, "http.route", route_template)

            # Record metrics
            try:
                ctr = meter.create_counter("http_requests_total")
                ctr.add(1, {
                    "method":      request.method,
                    "route":       route_template,
                    "status_code": str(status),
                })
                hist = meter.create_histogram("http_request_latency_ms")
                hist.record(latency, {"method": request.method, "route": route_template})
            except Exception:
                pass

            return response


# ════════════════════════════════════════════════════════════════════════════
# 3. Billing Trace Middleware
# ════════════════════════════════════════════════════════════════════════════
class BillingTraceMiddleware(BaseHTTPMiddleware):
    """
    Attaches billing context (org_id, user_id, plan) to the active span
    after auth middleware has populated request.state.
    """

    BILLING_ROUTES: frozenset = frozenset({
        "/api/billing", "/api/wallet", "/api/payments",
        "/api/invoices", "/api/subscriptions",
    })

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        response = await call_next(request)

        # Only annotate billing-related routes
        path = request.url.path
        if not any(path.startswith(r) for r in self.BILLING_ROUTES):
            return response

        try:
            if _OTEL_CORE:
                from opentelemetry import trace
                span = trace.get_current_span()
                state = request.state
                _safe_set(span, "billing.org_id",  getattr(state, "org_id",  ""))
                _safe_set(span, "billing.user_id", getattr(state, "user_id", ""))
                _safe_set(span, "billing.plan",    getattr(state, "plan",    ""))
        except Exception:
            pass

        return response


# ════════════════════════════════════════════════════════════════════════════
# 4. WebSocket Trace Middleware (ASGI-level)
# ════════════════════════════════════════════════════════════════════════════
class WebSocketTraceMiddleware:
    """
    ASGI middleware that wraps WebSocket connect/disconnect in spans.
    Applied directly to the ASGI app, not via BaseHTTPMiddleware.

    Usage in main.py:
        app.add_middleware(WebSocketTraceMiddleware)
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope.get("type") != "websocket":
            await self.app(scope, receive, send)
            return

        tracer = get_tracer()
        path   = scope.get("path", "/ws")
        start  = time.perf_counter()

        # Extract tenant / org from query string or headers
        query  = scope.get("query_string", b"").decode()
        org_id = ""
        for part in query.split("&"):
            if part.startswith("org_id="):
                org_id = part.split("=", 1)[1]
                break

        with tracer.start_as_current_span(f"websocket {path}") as span:
            _safe_set(span, "websocket.path",   path)
            _safe_set(span, "websocket.org_id", org_id)
            _safe_set(span, "peer.service",     "websocket-client")

            try:
                await self.app(scope, receive, send)
                if _OTEL_CORE:
                    from opentelemetry.trace import StatusCode
                    span.set_status(StatusCode.OK)
            except Exception as exc:
                if _OTEL_CORE:
                    from opentelemetry.trace import StatusCode
                    span.set_status(StatusCode.ERROR, str(exc))
                    span.record_exception(exc) if hasattr(span, "record_exception") else None
                raise
            finally:
                _safe_set(span, "websocket.session_ms",
                          round((time.perf_counter() - start) * 1000, 2))

                # Record WS metrics
                try:
                    meter = get_meter()
                    meter.create_counter("ws_connections_total").add(
                        1, {"path": path, "org_id": org_id}
                    )
                except Exception:
                    pass


# ════════════════════════════════════════════════════════════════════════════
# Helper: register all middleware on a FastAPI app in correct order
# ════════════════════════════════════════════════════════════════════════════
def register_all(app: Any) -> None:
    """
    Attach the full observability middleware stack to a FastAPI app.

    Call AFTER app creation, BEFORE route registration.

    Order (Starlette applies bottom-up):
      WebSocketTraceMiddleware  ← outermost for WS
      BillingTraceMiddleware
      OTelRequestMiddleware
      CorrelationMiddleware     ← innermost / first to run
    """
    app.add_middleware(WebSocketTraceMiddleware)
    app.add_middleware(BillingTraceMiddleware)
    app.add_middleware(OTelRequestMiddleware)
    app.add_middleware(CorrelationMiddleware)
    logger.info("[OTel] Observability middleware stack registered")
