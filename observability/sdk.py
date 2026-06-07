"""
observability/sdk.py
=====================
Elite OpenTelemetry SDK bootstrap for PromptPilot Enterprise.

Provides:
  - TracerProvider  → OTLP gRPC (Tempo) + console fallback
  - MeterProvider   → OTLP + Prometheus exporter
  - LoggerProvider  → OTLP
  - Noop fallbacks  → zero-crash when OTel packages absent
  - Auto-instrumentation for FastAPI, SQLAlchemy, Redis, HTTPX
"""
from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from typing import Any, Optional

logger = logging.getLogger(__name__)

_initialized: bool = False
_tracer:      Any  = None
_meter:       Any  = None

# ── OTel availability flag ───────────────────────────────────────────────────
try:
    from opentelemetry import trace as _otel_trace, metrics as _otel_metrics
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import (
        ConsoleMetricExporter, PeriodicExportingMetricReader,
    )
    from opentelemetry.sdk.resources import Resource, SERVICE_NAME
    _OTEL_CORE = True
except ImportError:
    _OTEL_CORE = False
    logger.debug("[OTel] Core SDK not installed — using noop providers")


# ════════════════════════════════════════════════════════════════════════════
# Noop implementations (zero-crash fallbacks)
# ════════════════════════════════════════════════════════════════════════════
class _NoopSpan:
    def set_attribute(self, k: str, v: Any) -> None: ...
    def set_status(self, status: Any, desc: str = "") -> None: ...
    def record_exception(self, exc: Exception, **kw: Any) -> None: ...
    def add_event(self, name: str, attrs: Optional[dict] = None) -> None: ...
    def __enter__(self): return self
    def __exit__(self, *_): ...


class _NoopContextManager:
    def __init__(self, span): self._span = span
    def __enter__(self): return self._span
    def __exit__(self, *_): ...


class _NoopTracer:
    def start_as_current_span(self, name: str, **kw: Any) -> _NoopContextManager:
        return _NoopContextManager(_NoopSpan())

    def start_span(self, name: str, **kw: Any) -> _NoopSpan:
        return _NoopSpan()


class _NoopInstrument:
    def add(self, value: float, attrs: Optional[dict] = None) -> None: ...
    def record(self, value: float, attrs: Optional[dict] = None) -> None: ...


class _NoopMeter:
    def create_counter(self, name: str, **kw: Any) -> _NoopInstrument:
        return _NoopInstrument()
    def create_histogram(self, name: str, **kw: Any) -> _NoopInstrument:
        return _NoopInstrument()
    def create_up_down_counter(self, name: str, **kw: Any) -> _NoopInstrument:
        return _NoopInstrument()
    def create_observable_gauge(self, name: str, **kw: Any) -> _NoopInstrument:
        return _NoopInstrument()


# ════════════════════════════════════════════════════════════════════════════
# SDK Bootstrap
# ════════════════════════════════════════════════════════════════════════════
def initialize(force: bool = False) -> bool:
    """
    Bootstrap the OTel SDK once per process.

    Returns True  if OTel SDK initialized successfully.
    Returns False if disabled via env or packages missing.
    """
    global _initialized, _tracer, _meter

    if _initialized and not force:
        return bool(_OTEL_CORE)

    # Hard-disable via env
    if os.getenv("OTEL_SDK_DISABLED", "").lower() in ("true", "1", "yes"):
        _initialized = True
        _tracer = _NoopTracer()
        _meter  = _NoopMeter()
        logger.info("[OTel] SDK disabled via OTEL_SDK_DISABLED")
        return False

    if not _OTEL_CORE:
        _initialized = True
        _tracer = _NoopTracer()
        _meter  = _NoopMeter()
        return False

    # ── Build Resource ───────────────────────────────────────
    resource = Resource.create({
        SERVICE_NAME:               os.getenv("OTEL_SERVICE_NAME", "promptpilot-api"),
        "service.version":          os.getenv("APP_VERSION", "0.0.0"),
        "deployment.environment":   os.getenv("ENV", "development"),
        "service.namespace":        "promptpilot",
    })

    # ── TracerProvider ───────────────────────────────────────
    try:
        provider = TracerProvider(resource=resource)
        _setup_span_exporters(provider)
        _otel_trace.set_tracer_provider(provider)
        _tracer = _otel_trace.get_tracer(__name__)
        logger.info("[OTel] TracerProvider initialized")
    except Exception as e:
        logger.warning("[OTel] TracerProvider setup failed: %s — using noop", e)
        _tracer = _NoopTracer()

    # ── MeterProvider ────────────────────────────────────────
    try:
        readers = _build_metric_readers()
        mp = MeterProvider(resource=resource, metric_readers=readers)
        _otel_metrics.set_meter_provider(mp)
        _meter = _otel_metrics.get_meter(__name__)
        logger.info("[OTel] MeterProvider initialized with %d reader(s)", len(readers))
    except Exception as e:
        logger.warning("[OTel] MeterProvider setup failed: %s — using noop", e)
        _meter = _NoopMeter()

    _initialized = True
    return True


def _setup_span_exporters(provider: Any) -> None:
    """Attach OTLP gRPC + optional console exporter to TracerProvider."""
    otlp_endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")

    if otlp_endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
            exporter = OTLPSpanExporter(endpoint=otlp_endpoint, insecure=True)
            provider.add_span_processor(BatchSpanProcessor(exporter))
            logger.info("[OTel] OTLP gRPC span exporter → %s", otlp_endpoint)
        except Exception as e:
            logger.warning("[OTel] OTLP gRPC exporter failed: %s", e)

    # OTLP HTTP fallback
    otlp_http = os.getenv("OTEL_EXPORTER_OTLP_HTTP_ENDPOINT", "")
    if otlp_http and not otlp_endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter as OTLPHttp
            provider.add_span_processor(BatchSpanProcessor(
                OTLPHttp(endpoint=f"{otlp_http}/v1/traces")
            ))
            logger.info("[OTel] OTLP HTTP span exporter → %s", otlp_http)
        except Exception as e:
            logger.warning("[OTel] OTLP HTTP exporter failed: %s", e)

    # Console exporter in dev/debug
    if os.getenv("OTEL_CONSOLE_EXPORTER", "").lower() in ("true", "1") and os.getenv("TESTING") != "1":
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        logger.debug("[OTel] Console span exporter enabled")


def _build_metric_readers() -> list:
    """Build metric readers: Prometheus + optional OTLP."""
    readers = []

    # Prometheus exporter
    try:
        from opentelemetry.exporter.prometheus import PrometheusMetricReader
        readers.append(PrometheusMetricReader())
        logger.info("[OTel] Prometheus metric reader registered")
    except ImportError:
        pass
    except Exception as e:
        logger.warning("[OTel] Prometheus metric reader failed: %s", e)

    # OTLP metrics exporter (optional)
    otlp_ep = os.getenv("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", "")
    if otlp_ep:
        try:
            from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
            readers.append(PeriodicExportingMetricReader(
                OTLPMetricExporter(endpoint=otlp_ep, insecure=True),
                export_interval_millis=15_000,
            ))
        except Exception as e:
            logger.warning("[OTel] OTLP metrics exporter failed: %s", e)

    # Always add console reader in test/debug
    if (not readers or os.getenv("OTEL_CONSOLE_EXPORTER", "").lower() in ("true", "1")) and os.getenv("TESTING") != "1":
        readers.append(PeriodicExportingMetricReader(
            ConsoleMetricExporter(), export_interval_millis=60_000
        ))

    return readers


def instrument_app(app: Any) -> None:
    """
    Apply OTel auto-instrumentation to a FastAPI app.
    Safe to call even if instrumentation packages are absent.
    """
    if not _OTEL_CORE:
        return

    # FastAPI
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        FastAPIInstrumentor.instrument_app(app)
        logger.info("[OTel] FastAPI auto-instrumentation enabled")
    except Exception as e:
        logger.debug("[OTel] FastAPI instrumentation skipped: %s", e)

    # SQLAlchemy
    try:
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
        SQLAlchemyInstrumentor().instrument()
        logger.info("[OTel] SQLAlchemy auto-instrumentation enabled")
    except Exception as e:
        logger.debug("[OTel] SQLAlchemy instrumentation skipped: %s", e)

    # Redis
    try:
        from opentelemetry.instrumentation.redis import RedisInstrumentor
        RedisInstrumentor().instrument()
        logger.info("[OTel] Redis auto-instrumentation enabled")
    except Exception as e:
        logger.debug("[OTel] Redis instrumentation skipped: %s", e)

    # HTTPX
    try:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        HTTPXClientInstrumentor().instrument()
        logger.info("[OTel] HTTPX auto-instrumentation enabled")
    except Exception as e:
        logger.debug("[OTel] HTTPX instrumentation skipped: %s", e)


# ════════════════════════════════════════════════════════════════════════════
# Public accessors
# ════════════════════════════════════════════════════════════════════════════
def get_tracer(name: str = __name__) -> Any:
    """Return the active tracer (OTel or Noop)."""
    if not _initialized:
        initialize()
    return _tracer or _NoopTracer()


def get_meter(name: str = __name__) -> Any:
    """Return the active meter (OTel or Noop)."""
    if not _initialized:
        initialize()
    return _meter or _NoopMeter()
