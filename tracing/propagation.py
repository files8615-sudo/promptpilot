"""
tracing/propagation.py
=======================
W3C TraceContext propagation utilities for cross-service trace stitching.

Provides:
  inject_headers()     — inject traceparent/tracestate into outgoing requests
  extract_context()    — extract context from incoming request headers
  make_carrier()       — build a carrier dict from FastAPI Request
  child_span()         — create a child span from an extracted context
  format_traceparent() — produce a W3C traceparent string from current span
  log_with_trace()     — structured log dict with trace_id/span_id fields
"""
from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

try:
    from opentelemetry import trace, context as otel_context
    from opentelemetry.propagate import extract, inject
    from opentelemetry.context import attach, detach
    from opentelemetry.trace import SpanKind, StatusCode, NonRecordingSpan
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
    from opentelemetry.baggage.propagation import W3CBaggagePropagator
    from opentelemetry.propagators.composite import CompositePropagator
    _OTel = True
except ImportError:
    _OTel = False


_propagator = None

def _get_propagator():
    global _propagator
    if _propagator is None and _OTel:
        try:
            _propagator = CompositePropagator([
                TraceContextTextMapPropagator(),
                W3CBaggagePropagator(),
            ])
        except Exception:
            _propagator = TraceContextTextMapPropagator() if _OTel else None
    return _propagator


# ────────────────────────────────────────────────────────────────
def inject_headers(headers: Dict[str, str]) -> Dict[str, str]:
    """
    Inject W3C traceparent (+ baggage) into a mutable headers dict.
    Call before making outbound HTTP / gRPC calls.
    """
    if not _OTel:
        return headers
    try:
        prop = _get_propagator()
        if prop:
            prop.inject(headers)
    except Exception as e:
        logger.debug("trace inject_headers failed: %s", e)
    return headers


def extract_context(headers: Dict[str, str]) -> Any:
    """
    Extract OTel context from incoming HTTP headers.
    Returns an OTel Context object (or None if unavailable).
    """
    if not _OTel:
        return None
    try:
        prop = _get_propagator()
        if prop:
            return prop.extract(headers)
    except Exception as e:
        logger.debug("trace extract_context failed: %s", e)
    return None


def make_carrier(request) -> Dict[str, str]:
    """Build a string→string header carrier from a FastAPI/Starlette Request."""
    try:
        return dict(request.headers)
    except Exception:
        return {}


def format_traceparent() -> str:
    """Return the W3C traceparent string for the current active span."""
    if not _OTel:
        return ""
    try:
        span = trace.get_current_span()
        ctx  = span.get_span_context()
        if ctx and ctx.trace_id and ctx.span_id:
            version   = "00"
            trace_id  = format(ctx.trace_id, "032x")
            span_id   = format(ctx.span_id, "016x")
            flags     = "01" if ctx.trace_flags else "00"
            return f"{version}-{trace_id}-{span_id}-{flags}"
    except Exception:
        pass
    return ""


def current_trace_id() -> str:
    """Return hex trace ID of the currently active span."""
    if not _OTel:
        return ""
    try:
        ctx = trace.get_current_span().get_span_context()
        if ctx and ctx.trace_id:
            return format(ctx.trace_id, "032x")
    except Exception:
        pass
    return ""


def current_span_id() -> str:
    """Return hex span ID of the currently active span."""
    if not _OTel:
        return ""
    try:
        ctx = trace.get_current_span().get_span_context()
        if ctx and ctx.span_id:
            return format(ctx.span_id, "016x")
    except Exception:
        pass
    return ""


def log_with_trace(message: str, **fields) -> Dict[str, Any]:
    """
    Build a structured log dict with trace correlation fields.

    Usage:
        logger.info(json.dumps(log_with_trace("billing.debit", amount=0.05)))
    """
    return {
        "message":  message,
        "trace_id": current_trace_id() or "no-trace",
        "span_id":  current_span_id()  or "no-span",
        **fields,
    }


def attach_context(headers: Dict[str, str]):
    """
    Attach extracted trace context to current thread/task.
    Returns a token for detach().
    """
    if not _OTel:
        return None
    ctx = extract_context(headers)
    if ctx:
        try:
            return attach(ctx)
        except Exception:
            pass
    return None


def detach_context(token) -> None:
    if not _OTel or token is None:
        return
    try:
        detach(token)
    except Exception:
        pass


def correlation_id_or_new(headers: Dict[str, str]) -> str:
    """Return X-Correlation-ID from headers, or generate a new UUID4."""
    return (
        headers.get("x-correlation-id")
        or headers.get("X-Correlation-ID")
        or headers.get("x-request-id")
        or str(uuid.uuid4())
    )
