"""
telemetry/tracing.py
--------------------
Full OpenTelemetry distributed tracing for the Prompt Intelligence Engine.

Instruments every pipeline stage as a named span:
  API -> Compliance -> Analyzer -> Composer -> LLM -> Evaluator -> Optimizer -> Versioning

Each span carries:
  - tenant_id, user_id
  - model, provider
  - token_count, cost_usd
  - stage_latency_ms

OTLP export is configurable via OTEL_EXPORTER_OTLP_ENDPOINT env var.
Falls back gracefully when OpenTelemetry packages are not installed.
"""
from __future__ import annotations

import contextlib
import logging
import os
import time
from contextlib import asynccontextmanager, contextmanager
from typing import Any, Dict, Generator, Iterator, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Attempt to import OpenTelemetry. Degrade gracefully if not installed.
# ---------------------------------------------------------------------------
try:
    from opentelemetry import trace
    from opentelemetry.context import attach, detach
    from opentelemetry.propagate import extract as otel_extract
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.trace import SpanKind, StatusCode
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

    _OTEL_AVAILABLE = True
except ImportError:
    _OTEL_AVAILABLE = False
    trace = None  # type: ignore

try:
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter  # type: ignore
    _OTLP_AVAILABLE = True
except ImportError:
    _OTLP_AVAILABLE = False

SERVICE_NAME = os.getenv("OTEL_SERVICE_NAME", "prompt-intelligence-engine")
OTLP_ENDPOINT = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")

# Singleton tracer
_tracer: Optional[Any] = None
_provider_initialized = False


def _build_tracer() -> Optional[Any]:
    """Initialize the TracerProvider and return a tracer. Called once at startup."""
    global _provider_initialized
    if not _OTEL_AVAILABLE or _provider_initialized:
        return _tracer

    try:
        resource = Resource.create({"service.name": SERVICE_NAME})
        provider = TracerProvider(resource=resource)

        if _OTLP_AVAILABLE and OTLP_ENDPOINT:
            exporter = OTLPSpanExporter(endpoint=OTLP_ENDPOINT, insecure=True)
            provider.add_span_processor(BatchSpanProcessor(exporter))
            logger.info("tracing: OTLP exporter configured -> %s", OTLP_ENDPOINT)
        else:
            # Use console/noop exporter in dev
            from opentelemetry.sdk.trace.export import SimpleSpanProcessor
            from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
            _dev_exporter = InMemorySpanExporter()
            provider.add_span_processor(SimpleSpanProcessor(_dev_exporter))
            logger.debug("tracing: using in-memory span exporter (dev mode)")

        trace.set_tracer_provider(provider)
        _provider_initialized = True
        return trace.get_tracer(SERVICE_NAME)

    except Exception as exc:
        logger.warning("tracing: failed to initialize OTEL provider: %s", exc)
        return None


def get_tracer() -> Optional[Any]:
    global _tracer
    if _tracer is None:
        _tracer = _build_tracer()
    return _tracer


# ---------------------------------------------------------------------------
# Pipeline stage names (canonical)
# ---------------------------------------------------------------------------
class Stage:
    API = "api.request"
    COMPLIANCE = "compliance.check"
    ANALYZER = "analysis.heuristic"
    COMPOSER = "prompt.compose"
    LLM = "llm.enhance"
    EVALUATOR = "prompt.evaluate"
    OPTIMIZER = "optimizer.iterate"
    VERSIONING = "versioning.save"
    OUTPUT_SAFETY = "output.safety_filter"
    QUEUE = "queue.enqueue"
    MEMORY = "memory.retrieve"


# ---------------------------------------------------------------------------
# Span context manager (sync + async variants)
# ---------------------------------------------------------------------------
@contextmanager
def pipeline_span(
    stage: str,
    *,
    tenant_id: str = "unknown",
    model: str = "",
    provider: str = "",
    token_count: int = 0,
    cost_usd: float = 0.0,
    extra_attrs: Optional[Dict[str, Any]] = None,
) -> Iterator[Optional[Any]]:
    """
    Synchronous context manager for a pipeline stage span.

    Usage:
        with pipeline_span(Stage.COMPLIANCE, tenant_id=tid) as span:
            ...
            if span:
                span.set_attribute("issues_found", 3)
    """
    tracer = get_tracer()
    if tracer is None or not _OTEL_AVAILABLE:
        yield None
        return

    start = time.perf_counter()
    with tracer.start_as_current_span(stage, kind=SpanKind.INTERNAL) as span:  # type: ignore[attr-defined]
        try:
            _set_common_attrs(span, stage, tenant_id, model, provider, token_count, cost_usd, extra_attrs)
            yield span
            span.set_status(StatusCode.OK)  # type: ignore[arg-type]
        except Exception as exc:
            if _OTEL_AVAILABLE:
                span.set_status(StatusCode.ERROR, str(exc))  # type: ignore[arg-type]
                span.record_exception(exc)
            raise
        finally:
            latency_ms = (time.perf_counter() - start) * 1000
            _safe_set(span, "stage.latency_ms", round(latency_ms, 2))


@asynccontextmanager
async def async_pipeline_span(
    stage: str,
    *,
    tenant_id: str = "unknown",
    model: str = "",
    provider: str = "",
    token_count: int = 0,
    cost_usd: float = 0.0,
    extra_attrs: Optional[Dict[str, Any]] = None,
):
    """
    Async context manager for a pipeline stage span.

    Usage:
        async with async_pipeline_span(Stage.LLM, tenant_id=tid, model="gpt-4") as span:
            result = await llm.call(...)
    """
    tracer = get_tracer()
    if tracer is None or not _OTEL_AVAILABLE:
        yield None
        return

    start = time.perf_counter()
    with tracer.start_as_current_span(stage, kind=SpanKind.INTERNAL) as span:  # type: ignore[attr-defined]
        try:
            _set_common_attrs(span, stage, tenant_id, model, provider, token_count, cost_usd, extra_attrs)
            yield span
            if _OTEL_AVAILABLE:
                span.set_status(StatusCode.OK)  # type: ignore[arg-type]
        except Exception as exc:
            if _OTEL_AVAILABLE:
                span.set_status(StatusCode.ERROR, str(exc))  # type: ignore[arg-type]
                span.record_exception(exc)
            raise
        finally:
            latency_ms = (time.perf_counter() - start) * 1000
            _safe_set(span, "stage.latency_ms", round(latency_ms, 2))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _set_common_attrs(
    span: Any,
    stage: str,
    tenant_id: str,
    model: str,
    provider: str,
    token_count: int,
    cost_usd: float,
    extra_attrs: Optional[Dict[str, Any]],
) -> None:
    _safe_set(span, "pipeline.stage", stage)
    _safe_set(span, "tenant.id", tenant_id)
    if model:
        _safe_set(span, "llm.model", model)
    if provider:
        _safe_set(span, "llm.provider", provider)
    if token_count:
        _safe_set(span, "llm.token_count", token_count)
    if cost_usd:
        _safe_set(span, "llm.cost_usd", cost_usd)
    if extra_attrs:
        for k, v in extra_attrs.items():
            _safe_set(span, k, v)


def _safe_set(span: Any, key: str, value: Any) -> None:
    try:
        if span is not None:
            span.set_attribute(key, value)
    except Exception:
        pass


def get_current_trace_id() -> str:
    """Return the current W3C trace ID as a hex string, or 'no-trace'."""
    if not _OTEL_AVAILABLE:
        return "no-trace"
    try:
        ctx = trace.get_current_span().get_span_context()  # type: ignore
        if ctx and ctx.trace_id:
            return format(ctx.trace_id, "032x")
    except Exception:
        pass
    return "no-trace"


def extract_trace_context_from_headers(headers: Dict[str, str]) -> Any:
    """Extract W3C trace context from incoming HTTP headers for context propagation."""
    if not _OTEL_AVAILABLE:
        return None
    try:
        propagator = TraceContextTextMapPropagator()
        return propagator.extract(carrier=headers)
    except Exception:
        return None


def inject_trace_context_to_headers(headers: Dict[str, str]) -> Dict[str, str]:
    """Inject the current trace context into outgoing HTTP headers."""
    if not _OTEL_AVAILABLE:
        return headers
    try:
        propagator = TraceContextTextMapPropagator()
        propagator.inject(carrier=headers)
    except Exception:
        pass
    return headers


# ---------------------------------------------------------------------------
# FastAPI middleware for per-request root span + trace ID propagation
# ---------------------------------------------------------------------------
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp
from fastapi import Request, Response


class OTelTracingMiddleware(BaseHTTPMiddleware):
    """
    Injects a root HTTP span for every request and propagates trace context.
    Adds X-Trace-ID response header for client-side correlation.
    """

    def __init__(self, app: ASGIApp):
        super().__init__(app)
        get_tracer()  # warm up tracer at startup

    async def dispatch(self, request: Request, call_next):
        tracer = get_tracer()
        incoming_headers = dict(request.headers)
        trace_ctx = extract_trace_context_from_headers(incoming_headers)

        tenant_id = str(getattr(request.state, "tenant_id", None) or "unknown")
        span_name = f"HTTP {request.method} {request.url.path}"

        if tracer and _OTEL_AVAILABLE:
            token = attach(trace_ctx) if trace_ctx else None
            start = time.perf_counter()

            with tracer.start_as_current_span(  # type: ignore[attr-defined]
                span_name,
                kind=SpanKind.SERVER,  # type: ignore
            ) as span:
                _safe_set(span, "http.method", request.method)
                _safe_set(span, "http.url", str(request.url))
                _safe_set(span, "http.route", request.url.path)
                _safe_set(span, "tenant.id", tenant_id)

                try:
                    response: Response = await call_next(request)
                    _safe_set(span, "http.status_code", response.status_code)
                    if 400 <= response.status_code < 600:
                        span.set_status(StatusCode.ERROR)  # type: ignore
                    else:
                        span.set_status(StatusCode.OK)  # type: ignore
                except Exception as exc:
                    span.set_status(StatusCode.ERROR, str(exc))  # type: ignore
                    span.record_exception(exc)
                    raise
                finally:
                    latency = (time.perf_counter() - start) * 1000
                    _safe_set(span, "http.latency_ms", round(latency, 2))
                    if token is not None:
                        detach(token)

            trace_id = get_current_trace_id()
        else:
            response = await call_next(request)
            trace_id = "no-otel"

        try:
            response.headers["X-Trace-ID"] = trace_id
        except Exception:
            pass

        return response
