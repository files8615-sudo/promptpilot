"""Telemetry setup: OpenTelemetry TracerProvider with optional OTLP exporter.

This module provides hyperscale distributed trace instrumentation.
It supports W3C Trace Context propagation across Kafka/Redis boundaries,
and automatic Tenant ID injection.
"""
from __future__ import annotations

import logging
import os
import contextvars
from contextlib import contextmanager
from typing import Optional, Dict

logger = logging.getLogger(__name__)

_tracer = None
_otel_available = False

# ContextVar for tenant-aware telemetry partitioning
current_tenant_id = contextvars.ContextVar("current_tenant_id", default="UNKNOWN_TENANT")

class _NoopSpan:
    def set_attribute(self, k: str, v: Any) -> None: pass
    def set_status(self, status: Any, desc: str = "") -> None: pass
    def record_exception(self, exc: Exception, **kw: Any) -> None: pass
    def add_event(self, name: str, attrs: Optional[dict] = None) -> None: pass
    def __enter__(self): return self
    def __exit__(self, *_): pass

try:
    from opentelemetry import trace
    from opentelemetry.propagate import extract, inject
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
    
    try:
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    except Exception:
        OTLPSpanExporter = None

    _otel_available = True

    def setup_otel(service_name: str = "enterprise_runtime") -> None:
        global _tracer
        endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
        resource = Resource.create({"service.name": service_name})
        provider = TracerProvider(resource=resource)

        if os.getenv("TESTING") != "1":
            if endpoint and OTLPSpanExporter is not None:
                exporter = OTLPSpanExporter(endpoint=endpoint)
                logger.info("OpenTelemetry: using OTLP exporter %s", endpoint)
            else:
                exporter = ConsoleSpanExporter()
                logger.info("OpenTelemetry: using ConsoleSpanExporter (no OTLP endpoint configured)")

            processor = BatchSpanProcessor(exporter)
            provider.add_span_processor(processor)
        
        trace.set_tracer_provider(provider)
        _tracer = trace.get_tracer(service_name)

    @contextmanager
    def start_span(name: str, headers: Optional[Dict[str, str]] = None, **attrs):
        """Context manager that starts an OpenTelemetry span.
        If `headers` are provided (e.g., from Kafka), it extracts the parent context.
        """
        if not _otel_available or _tracer is None:
            yield _NoopSpan()
            return

        context = extract(headers) if headers else None
        
        with _tracer.start_as_current_span(name, context=context) as span:
            # Automatic Tenant Partitioning
            span.set_attribute("tenant_id", current_tenant_id.get())
            
            for k, v in attrs.items():
                try:
                    span.set_attribute(k, v)
                except Exception:
                    pass
            yield span

    def inject_context(headers: Dict[str, str]) -> None:
        """Injects the current OTEL span context into a carrier dict (e.g. for Kafka/Redis)."""
        if _otel_available:
            inject(headers)

except Exception:
    _otel_available = False

    def setup_otel(service_name: str = "enterprise_runtime") -> None:
        logger.info("OpenTelemetry not configured. Running in Fallback Mode.")

    @contextmanager
    def start_span(name: str, headers: Optional[Dict[str, str]] = None, **attrs):
        yield _NoopSpan()

    def inject_context(headers: Dict[str, str]) -> None:
        pass

def get_tracer_available() -> bool:
    return _otel_available
