"""
observability/instruments.py
============================
Domain-specific instrumentation for billing, WebSocket, provider routing,
Redis Streams, semantic cache, and extension telemetry.
"""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager, contextmanager
from typing import Any, Dict, Optional

from observability.sdk import get_tracer, get_meter, _OTEL_CORE

logger = logging.getLogger(__name__)

try:
    from opentelemetry.trace import SpanKind, StatusCode
    _OTel = True
except ImportError:
    _OTel = False


def _safe(span, k, v):
    try:
        if span and hasattr(span, "set_attribute"):
            span.set_attribute(k, v)
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════
# 1. BILLING INSTRUMENTATION
# ══════════════════════════════════════════════════════════════════
@asynccontextmanager
async def billing_span(
    event_type: str,
    *,
    user_id: str = "",
    org_id: str = "",
    amount_usd: float = 0.0,
    provider: str = "",
    idempotency_key: str = "",
    extra: Optional[Dict[str, Any]] = None,
):
    """
    Wraps a billing operation in a named span.

    Usage:
        async with billing_span("wallet.debit", user_id=uid, amount_usd=0.05) as span:
            await ledger.debit(uid, 0.05)
    """
    tracer = get_tracer()
    start  = time.perf_counter()
    with tracer.start_as_current_span(
        f"billing.{event_type}",
        kind=SpanKind.INTERNAL if _OTel else None,
    ) as span:
        _safe(span, "billing.event_type",    event_type)
        _safe(span, "billing.user_id",       user_id)
        _safe(span, "billing.org_id",        org_id)
        _safe(span, "billing.amount_usd",    round(amount_usd, 6))
        _safe(span, "billing.provider",      provider)
        _safe(span, "billing.idempotency_key", idempotency_key)
        if extra:
            for k, v in extra.items():
                _safe(span, f"billing.{k}", str(v))
        try:
            yield span
            if _OTel:
                span.set_status(StatusCode.OK)
        except Exception as exc:
            if _OTel:
                span.set_status(StatusCode.ERROR, str(exc))
                span.record_exception(exc)
            raise
        finally:
            _safe(span, "billing.latency_ms", round((time.perf_counter() - start) * 1000, 2))


@asynccontextmanager
async def wallet_reconciliation_span(org_id: str, drift_usd: float = 0.0):
    """Span for wallet reconciliation loop runs."""
    tracer = get_tracer()
    with tracer.start_as_current_span("billing.wallet.reconcile") as span:
        _safe(span, "wallet.org_id",    org_id)
        _safe(span, "wallet.drift_usd", round(drift_usd, 6))
        try:
            yield span
            if abs(drift_usd) > 0.01:
                _safe(span, "wallet.drift_alert", True)
                span.add_event("reconciliation.drift_detected", {
                    "drift_usd": str(round(drift_usd, 6))
                }) if hasattr(span, "add_event") else None
        except Exception as exc:
            if _OTel:
                span.set_status(StatusCode.ERROR, str(exc))
            raise


# ══════════════════════════════════════════════════════════════════
# 2. PROVIDER ROUTING INSTRUMENTATION
# ══════════════════════════════════════════════════════════════════
@asynccontextmanager
async def provider_span(
    provider: str,
    model: str,
    *,
    tenant_id: str = "",
    org_id: str = "",
    prompt_tokens: int = 0,
    routing_mode: str = "auto",
    request_id: str = "",
):
    """
    Wraps an LLM provider API call in a CLIENT span.

    Usage:
        async with provider_span("groq", "llama-3-70b", tenant_id=tid) as span:
            result = await groq_client.complete(...)
            if span: span.set_attribute("llm.completion_tokens", result.usage.completion_tokens)
    """
    tracer = get_tracer()
    start  = time.perf_counter()
    with tracer.start_as_current_span(
        f"llm.provider.{provider}",
        kind=SpanKind.CLIENT if _OTel else None,
    ) as span:
        _safe(span, "llm.provider",        provider)
        _safe(span, "llm.model",           model)
        _safe(span, "llm.routing_mode",    routing_mode)
        _safe(span, "llm.prompt_tokens",   prompt_tokens)
        _safe(span, "tenant.id",           tenant_id)
        _safe(span, "org.id",              org_id)
        _safe(span, "llm.request_id",      request_id)
        _safe(span, "peer.service",        f"llm-{provider}")
        try:
            yield span
            if _OTel:
                span.set_status(StatusCode.OK)
        except Exception as exc:
            if _OTel:
                span.set_status(StatusCode.ERROR, str(exc))
                span.record_exception(exc)
                span.add_event("llm.provider_error", {"error": str(exc)[:256]}) if hasattr(span, "add_event") else None
            raise
        finally:
            latency = round((time.perf_counter() - start) * 1000, 2)
            _safe(span, "llm.latency_ms", latency)
            # Record to meter
            try:
                meter = get_meter()
                hist  = meter.create_histogram(
                    "llm_provider_latency_ms",
                    description="LLM provider call latency (ms)",
                    unit="ms",
                )
                hist.record(latency, {"provider": provider, "model": model,
                                      "routing_mode": routing_mode, "env": __import__("os").getenv("ENV", "dev")})
            except Exception:
                pass


def record_provider_error(provider: str, model: str, error_type: str) -> None:
    """Increment provider error counter."""
    try:
        meter = get_meter()
        ctr   = meter.create_counter("llm_provider_errors_total",
                                     description="Total LLM provider errors")
        ctr.add(1, {"provider": provider, "model": model, "error_type": error_type})
    except Exception:
        pass


def record_routing_decision(
    selected_provider: str,
    model: str,
    routing_mode: str,
    fallback: bool = False,
    margin_pct: float = 0.0,
) -> None:
    """Counter for routing decisions — powers provider heatmap."""
    try:
        meter = get_meter()
        ctr = meter.create_counter("llm_routing_decisions_total",
                                   description="Model routing decisions by provider/mode")
        ctr.add(1, {
            "provider":  selected_provider,
            "model":     model,
            "mode":      routing_mode,
            "fallback":  str(fallback),
        })
        if margin_pct > 0:
            hist = meter.create_histogram("llm_routing_margin_pct",
                                          description="Estimated margin % per routing decision",
                                          unit="%")
            hist.record(margin_pct, {"provider": selected_provider, "mode": routing_mode})
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════
# 3. REDIS STREAMS INSTRUMENTATION
# ══════════════════════════════════════════════════════════════════
@asynccontextmanager
async def redis_stream_span(
    operation: str,
    stream: str,
    *,
    group: str = "",
    consumer: str = "",
    message_id: str = "",
):
    """
    Span for Redis Streams produce/consume operations.

    operation: "xadd" | "xread" | "xack" | "xclaim" | "xpending"
    """
    tracer = get_tracer()
    start  = time.perf_counter()
    with tracer.start_as_current_span(
        f"redis.streams.{operation}",
        kind=(SpanKind.PRODUCER if operation == "xadd" else SpanKind.CONSUMER) if _OTel else None,
    ) as span:
        _safe(span, "messaging.system",          "redis")
        _safe(span, "messaging.destination",     stream)
        _safe(span, "messaging.operation",       operation)
        _safe(span, "messaging.consumer_group",  group)
        _safe(span, "messaging.consumer_id",     consumer)
        _safe(span, "messaging.message_id",      message_id)
        try:
            yield span
            if _OTel:
                span.set_status(StatusCode.OK)
        except Exception as exc:
            if _OTel:
                span.set_status(StatusCode.ERROR, str(exc))
                span.record_exception(exc)
            raise
        finally:
            _safe(span, "redis.latency_ms", round((time.perf_counter() - start) * 1000, 2))


def record_stream_lag(stream: str, group: str, lag: int) -> None:
    """Gauge for consumer group lag — triggers queue lag alerts."""
    try:
        meter = get_meter()
        gauge = meter.create_up_down_counter("redis_stream_consumer_lag",
                                             description="Redis stream consumer group lag")
        gauge.add(lag, {"stream": stream, "group": group})
    except Exception:
        pass


def record_dlq_event(stream: str, reason: str) -> None:
    """Counter for dead-letter-queue events."""
    try:
        meter = get_meter()
        ctr = meter.create_counter("redis_dlq_events_total",
                                   description="Dead-letter queue events")
        ctr.add(1, {"stream": stream, "reason": reason})
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════
# 4. CACHE INSTRUMENTATION
# ══════════════════════════════════════════════════════════════════
def record_cache_result(cache_type: str, hit: bool, tenant_id: str = "", model: str = "") -> None:
    """
    Record semantic / response cache hit or miss.
    Powers cache degradation alerts.
    """
    try:
        meter   = get_meter()
        outcome = "hit" if hit else "miss"
        ctr = meter.create_counter("cache_operations_total",
                                   description="Cache hit/miss by cache type")
        ctr.add(1, {"cache_type": cache_type, "outcome": outcome,
                    "tenant_id": tenant_id, "model": model})
    except Exception:
        pass


@contextmanager
def cache_span(cache_type: str, key_hash: str = ""):
    """Span for cache lookup operations."""
    tracer = get_tracer()
    start  = time.perf_counter()
    with tracer.start_as_current_span(f"cache.lookup.{cache_type}") as span:
        _safe(span, "cache.type",     cache_type)
        _safe(span, "cache.key_hash", key_hash[:64] if key_hash else "")
        hit = False
        try:
            yield span
            hit = bool(getattr(span, "_cache_hit", False))
        finally:
            _safe(span, "cache.latency_ms", round((time.perf_counter() - start) * 1000, 2))


# ══════════════════════════════════════════════════════════════════
# 5. WEBSOCKET INSTRUMENTATION
# ══════════════════════════════════════════════════════════════════
def record_ws_event(event: str, tenant_id: str = "", org_id: str = "") -> None:
    """
    Counter for WebSocket lifecycle events.
    event: "connect" | "disconnect" | "message_rx" | "message_tx" | "reconnect" | "error"
    """
    try:
        meter = get_meter()
        ctr = meter.create_counter("websocket_events_total",
                                   description="WebSocket lifecycle event counts")
        ctr.add(1, {"event": event, "tenant_id": tenant_id, "org_id": org_id})
    except Exception:
        pass


def record_ws_reconnect(tenant_id: str, attempt: int, success: bool) -> None:
    """Track reconnect storms — triggers ws_reconnect_storm alert."""
    try:
        meter = get_meter()
        ctr = meter.create_counter("websocket_reconnects_total",
                                   description="WebSocket reconnect attempts")
        ctr.add(1, {"tenant_id": tenant_id, "attempt": str(min(attempt, 10)),
                    "success": str(success)})
    except Exception:
        pass


def record_ws_latency(latency_ms: float, message_type: str = "unknown") -> None:
    """Histogram for WebSocket message round-trip latency."""
    try:
        meter = get_meter()
        hist = meter.create_histogram("websocket_message_latency_ms",
                                      description="WebSocket message latency (ms)",
                                      unit="ms")
        hist.record(latency_ms, {"message_type": message_type})
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════
# 6. DB QUERY INSTRUMENTATION
# ══════════════════════════════════════════════════════════════════
@asynccontextmanager
async def db_span(operation: str, table: str = "", *, tenant_id: str = ""):
    """
    Span for explicit DB operations (use in service-layer code).
    Auto-instrumentation covers ORM level; this covers service-level semantics.
    """
    tracer = get_tracer()
    start  = time.perf_counter()
    with tracer.start_as_current_span(
        f"db.{operation}",
        kind=SpanKind.CLIENT if _OTel else None,
    ) as span:
        _safe(span, "db.system",    "postgresql")
        _safe(span, "db.operation", operation)
        _safe(span, "db.table",     table)
        _safe(span, "tenant.id",    tenant_id)
        try:
            yield span
            if _OTel:
                span.set_status(StatusCode.OK)
        except Exception as exc:
            if _OTel:
                span.set_status(StatusCode.ERROR, str(exc))
                span.record_exception(exc)
            raise
        finally:
            _safe(span, "db.latency_ms", round((time.perf_counter() - start) * 1000, 2))


# ══════════════════════════════════════════════════════════════════
# 7. EXTENSION TELEMETRY HELPERS
# ══════════════════════════════════════════════════════════════════
def record_extension_event(
    ext_type: str,
    event: str,
    *,
    user_id: str = "",
    version: str = "",
    success: bool = True,
    latency_ms: float = 0.0,
) -> None:
    """
    Counter for extension events (VS Code / Browser).
    ext_type: "vscode" | "browser"
    event: "auth_success" | "auth_failure" | "inference_request" |
           "ws_connect" | "ws_reconnect" | "org_switch" | "install" | "uninstall"
    """
    try:
        meter = get_meter()
        ctr = meter.create_counter("extension_events_total",
                                   description="Extension lifecycle and usage events")
        ctr.add(1, {
            "ext_type": ext_type,
            "event":    event,
            "success":  str(success),
            "version":  version[:32] if version else "",
        })
        if latency_ms > 0:
            hist = meter.create_histogram("extension_operation_latency_ms",
                                          description="Extension operation latency (ms)",
                                          unit="ms")
            hist.record(latency_ms, {"ext_type": ext_type, "event": event})
    except Exception:
        pass


def record_extension_auth_failure(ext_type: str, reason: str, user_id: str = "") -> None:
    """Specialized counter for auth failures — triggers auth failure alert."""
    try:
        meter = get_meter()
        ctr = meter.create_counter("extension_auth_failures_total",
                                   description="Extension authentication failures")
        ctr.add(1, {"ext_type": ext_type, "reason": reason})
    except Exception:
        pass
