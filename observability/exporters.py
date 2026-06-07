"""
observability/exporters.py
===========================
Prometheus scrape endpoint + OTLP exporter configuration utilities.

Registers /metrics on the FastAPI app for Prometheus scraping.
Wires OTL HTTP exporter for HTTP-based Jaeger/Tempo endpoints.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

logger = logging.getLogger(__name__)


def register_prometheus_endpoint(app) -> None:
    """
    Add a /metrics endpoint to the FastAPI app for Prometheus scraping.
    Uses prometheus_client's exposition format.
    Skips gracefully if prometheus_client is not installed.
    """
    try:
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest, REGISTRY
        from starlette.responses import Response
        from fastapi import APIRouter

        router = APIRouter()

        @router.get("/metrics", include_in_schema=False)
        def metrics_endpoint():
            data = generate_latest(REGISTRY)
            return Response(content=data, media_type=CONTENT_TYPE_LATEST)

        app.include_router(router)
        logger.info("[OTel] /metrics endpoint registered for Prometheus scraping")
    except ImportError:
        logger.debug("[OTel] prometheus_client not installed — /metrics endpoint skipped")
    except Exception as e:
        logger.warning("[OTel] Failed to register /metrics endpoint: %s", e)


def get_otlp_http_exporter(endpoint: Optional[str] = None):
    """
    Return an OTLP HTTP span exporter for Jaeger / Grafana Tempo.
    Falls back to None if the package is not available.

    endpoint: e.g. "http://tempo:4318/v1/traces"
    """
    ep = endpoint or os.getenv("OTEL_EXPORTER_OTLP_HTTP_ENDPOINT", "http://localhost:4318")
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        logger.info("[OTel] OTLP HTTP exporter → %s", ep)
        return OTLPSpanExporter(endpoint=f"{ep}/v1/traces")
    except ImportError:
        logger.debug("[OTel] OTLP HTTP exporter package not available")
        return None


def get_jaeger_exporter(host: Optional[str] = None, port: int = 6831):
    """
    Return a Jaeger Thrift UDP exporter (legacy).
    Use OTLP gRPC instead for Jaeger ≥ 1.35.
    """
    h = host or os.getenv("JAEGER_AGENT_HOST", "localhost")
    p = int(os.getenv("JAEGER_AGENT_PORT", str(port)))
    try:
        from opentelemetry.exporter.jaeger.thrift import JaegerExporter
        logger.info("[OTel] Jaeger exporter → %s:%d", h, p)
        return JaegerExporter(agent_host_name=h, agent_port=p)
    except ImportError:
        logger.debug("[OTel] Jaeger exporter package not available — use OTLP instead")
        return None


def add_span_exporter(exporter: Any) -> None:
    """Attach an additional span exporter to the global TracerProvider."""
    try:
        from opentelemetry import trace
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        provider = trace.get_tracer_provider()
        provider.add_span_processor(BatchSpanProcessor(exporter))
        logger.info("[OTel] Additional span exporter attached: %s", type(exporter).__name__)
    except Exception as e:
        logger.warning("[OTel] Could not attach exporter: %s", e)
