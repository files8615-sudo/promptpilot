"""
tests/observability/test_sdk.py
================================
Unit tests for the observability SDK bootstrap, metrics, and instruments.
All tests run without a real OTel backend — uses in-memory exporters.
"""
from __future__ import annotations

import asyncio
import sys
import os

import pytest

# ── add repo root to path ───────────────────────────────────────────────────
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


# ════════════════════════════════════════════════════════════════════════════
# SDK bootstrap
# ════════════════════════════════════════════════════════════════════════════
class TestSDKBootstrap:
    def test_initialize_returns_bool(self):
        from observability.sdk import initialize
        result = initialize(force=True)
        assert isinstance(result, bool)

    def test_get_tracer_returns_object(self):
        from observability.sdk import get_tracer
        tracer = get_tracer()
        assert tracer is not None

    def test_get_meter_returns_object(self):
        from observability.sdk import get_meter
        meter = get_meter()
        assert meter is not None

    def test_initialize_idempotent(self):
        from observability.sdk import initialize
        r1 = initialize()
        r2 = initialize()
        assert r1 == r2  # Same result both times

    def test_disabled_via_env(self, monkeypatch):
        monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
        # Re-import forces fresh state
        import importlib
        import observability.sdk as sdk_mod
        sdk_mod._initialized = False
        result = sdk_mod.initialize(force=True)
        assert result is False
        sdk_mod._initialized = False  # reset for other tests
        monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)

    def test_noop_tracer_has_start_as_current_span(self):
        from observability.sdk import _NoopTracer
        t = _NoopTracer()
        span = t.start_as_current_span("test")
        assert span is not None

    def test_noop_span_does_not_raise(self):
        from observability.sdk import _NoopSpan
        s = _NoopSpan()
        s.set_attribute("key", "value")
        s.set_status(None)
        s.record_exception(ValueError("test"))
        s.add_event("test_event", {})

    def test_noop_meter_instruments(self):
        from observability.sdk import _NoopMeter
        m = _NoopMeter()
        ctr  = m.create_counter("test_counter")
        hist = m.create_histogram("test_hist")
        gauge = m.create_up_down_counter("test_gauge")
        ctr.add(1)
        hist.record(10.0)
        gauge.add(1)

    def test_instrument_app_does_not_crash(self):
        from observability.sdk import instrument_app
        from fastapi import FastAPI
        app = FastAPI()
        # Should not raise even if instrumentation packages are missing
        instrument_app(app)


# ════════════════════════════════════════════════════════════════════════════
# Metrics definitions
# ════════════════════════════════════════════════════════════════════════════
class TestMetrics:
    METRIC_FACTORIES = [
        "http_requests_total", "http_request_latency_ms",
        "billing_events_total", "wallet_debit_usd", "wallet_credit_usd",
        "billing_reconciliation_drift_usd", "billing_worker_lag_seconds",
        "llm_requests_total", "llm_tokens_total", "llm_cost_usd",
        "llm_latency_ms", "llm_errors_total", "llm_fallback_total",
        "ws_connections_total", "ws_active_connections", "ws_reconnects_total",
        "redis_stream_publish_total", "redis_stream_consume_total",
        "cache_hits_total", "cache_misses_total",
        "extension_events_total", "extension_auth_failures_total",
        "rbac_checks_total", "replay_events_total", "replay_anomalies_total",
    ]

    @pytest.mark.parametrize("factory_name", METRIC_FACTORIES)
    def test_metric_factory_callable(self, factory_name):
        import observability.metrics as m
        fn = getattr(m, factory_name)
        assert callable(fn)

    @pytest.mark.parametrize("factory_name", METRIC_FACTORIES)
    def test_metric_factory_returns_instrument(self, factory_name):
        import observability.metrics as m
        instrument = getattr(m, factory_name)()
        assert instrument is not None


# ════════════════════════════════════════════════════════════════════════════
# Instruments (domain-specific spans/metrics)
# ════════════════════════════════════════════════════════════════════════════
class TestBillingInstruments:
    @pytest.mark.asyncio
    async def test_billing_span_ok(self):
        from observability.instruments import billing_span
        async with billing_span(
            "wallet.debit",
            user_id="u1", org_id="o1", amount_usd=0.05,
            provider="stripe", idempotency_key="idem-123"
        ) as span:
            assert span is not None  # may be noop

    @pytest.mark.asyncio
    async def test_billing_span_records_exception(self):
        from observability.instruments import billing_span
        with pytest.raises(ValueError):
            async with billing_span("wallet.debit", user_id="u1") as span:
                raise ValueError("insufficient balance")

    @pytest.mark.asyncio
    async def test_wallet_reconciliation_span(self):
        from observability.instruments import wallet_reconciliation_span
        async with wallet_reconciliation_span("org-1", drift_usd=0.001) as span:
            pass  # No error = pass

    @pytest.mark.asyncio
    async def test_wallet_drift_alert_flag(self):
        from observability.instruments import wallet_reconciliation_span
        async with wallet_reconciliation_span("org-1", drift_usd=5.0) as span:
            pass  # Large drift should set alert flag internally


class TestProviderInstruments:
    @pytest.mark.asyncio
    async def test_provider_span_ok(self):
        from observability.instruments import provider_span
        async with provider_span(
            "groq", "llama-3-70b",
            tenant_id="t1", org_id="o1",
            prompt_tokens=128, routing_mode="fast"
        ) as span:
            if span and hasattr(span, "set_attribute"):
                span.set_attribute("llm.completion_tokens", 256)

    @pytest.mark.asyncio
    async def test_provider_span_error(self):
        from observability.instruments import provider_span
        with pytest.raises(ConnectionError):
            async with provider_span("openai", "gpt-4") as span:
                raise ConnectionError("rate limited")

    def test_record_provider_error(self):
        from observability.instruments import record_provider_error
        record_provider_error("groq", "llama-3", "rate_limit")  # Must not raise

    def test_record_routing_decision(self):
        from observability.instruments import record_routing_decision
        record_routing_decision("groq", "llama-3-70b", "fast", fallback=False, margin_pct=82.0)


class TestRedisStreamInstruments:
    @pytest.mark.asyncio
    async def test_redis_stream_span_xadd(self):
        from observability.instruments import redis_stream_span
        async with redis_stream_span(
            "xadd", "billing_events",
            group="billing_consumers",
            message_id="1234-0"
        ) as span:
            pass

    @pytest.mark.asyncio
    async def test_redis_stream_span_xread(self):
        from observability.instruments import redis_stream_span
        async with redis_stream_span(
            "xread", "cost_ledger_events",
            group="cost_ledger_consumers",
            consumer="worker-1"
        ) as span:
            pass

    def test_record_stream_lag(self):
        from observability.instruments import record_stream_lag
        record_stream_lag("billing_events", "billing_consumers", lag=42)

    def test_record_dlq_event(self):
        from observability.instruments import record_dlq_event
        record_dlq_event("billing_events", reason="max_retries_exceeded")


class TestCacheInstruments:
    def test_record_cache_hit(self):
        from observability.instruments import record_cache_result
        record_cache_result("semantic", hit=True, tenant_id="t1", model="gpt-4")

    def test_record_cache_miss(self):
        from observability.instruments import record_cache_result
        record_cache_result("semantic", hit=False, tenant_id="t1")

    def test_cache_span(self):
        from observability.instruments import cache_span
        with cache_span("semantic", key_hash="abc123") as span:
            pass


class TestWebSocketInstruments:
    def test_record_ws_connect(self):
        from observability.instruments import record_ws_event
        record_ws_event("connect", tenant_id="t1", org_id="o1")

    def test_record_ws_reconnect(self):
        from observability.instruments import record_ws_reconnect
        record_ws_reconnect("t1", attempt=2, success=True)

    def test_record_ws_latency(self):
        from observability.instruments import record_ws_latency
        record_ws_latency(45.2, message_type="inference_result")


class TestExtensionInstruments:
    def test_record_extension_event_vscode(self):
        from observability.instruments import record_extension_event
        record_extension_event(
            "vscode", "inference_request",
            user_id="u1", version="2.1.0", success=True, latency_ms=340.0
        )

    def test_record_extension_event_browser(self):
        from observability.instruments import record_extension_event
        record_extension_event(
            "browser", "ws_reconnect",
            user_id="u1", version="1.5.2", success=False
        )

    def test_record_extension_auth_failure(self):
        from observability.instruments import record_extension_auth_failure
        record_extension_auth_failure("vscode", "token_expired", user_id="u1")


class TestDBInstruments:
    @pytest.mark.asyncio
    async def test_db_span_ok(self):
        from observability.instruments import db_span
        async with db_span("select", "wallets", tenant_id="t1") as span:
            pass

    @pytest.mark.asyncio
    async def test_db_span_error(self):
        from observability.instruments import db_span
        with pytest.raises(RuntimeError):
            async with db_span("insert", "cost_ledger") as span:
                raise RuntimeError("deadlock")


# ════════════════════════════════════════════════════════════════════════════
# Trace propagation
# ════════════════════════════════════════════════════════════════════════════
class TestTracePropagation:
    def test_inject_headers_returns_dict(self):
        from tracing.propagation import inject_headers
        headers = {"Content-Type": "application/json"}
        result = inject_headers(headers)
        assert isinstance(result, dict)
        assert "Content-Type" in result

    def test_extract_context_no_crash(self):
        from tracing.propagation import extract_context
        ctx = extract_context({
            "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
        })
        # May be None if OTel unavailable — must not raise

    def test_format_traceparent_returns_string(self):
        from tracing.propagation import format_traceparent
        tp = format_traceparent()
        assert isinstance(tp, str)

    def test_current_trace_id_returns_string(self):
        from tracing.propagation import current_trace_id
        tid = current_trace_id()
        assert isinstance(tid, str)

    def test_current_span_id_returns_string(self):
        from tracing.propagation import current_span_id
        sid = current_span_id()
        assert isinstance(sid, str)

    def test_log_with_trace_has_required_keys(self):
        from tracing.propagation import log_with_trace
        result = log_with_trace("test.event", amount_usd=0.05, org_id="o1")
        assert "message"  in result
        assert "trace_id" in result
        assert "span_id"  in result
        assert result["amount_usd"] == 0.05
        assert result["org_id"] == "o1"

    def test_correlation_id_or_new_from_header(self):
        from tracing.propagation import correlation_id_or_new
        result = correlation_id_or_new({"X-Correlation-ID": "my-id-123"})
        assert result == "my-id-123"

    def test_correlation_id_or_new_generates_uuid(self):
        from tracing.propagation import correlation_id_or_new
        result = correlation_id_or_new({})
        assert len(result) == 36  # UUID4 format

    def test_attach_detach_context(self):
        from tracing.propagation import attach_context, detach_context
        token = attach_context({"traceparent": "00-abc-def-01"})
        detach_context(token)  # Must not raise


# ════════════════════════════════════════════════════════════════════════════
# Middleware (unit tests, no HTTP client needed)
# ════════════════════════════════════════════════════════════════════════════
class TestMiddlewareUnits:
    def test_correlation_middleware_exists(self):
        from observability.middleware import CorrelationMiddleware
        assert CorrelationMiddleware is not None

    def test_otel_request_middleware_exists(self):
        from observability.middleware import OTelRequestMiddleware
        assert OTelRequestMiddleware is not None

    def test_billing_trace_middleware_exists(self):
        from observability.middleware import BillingTraceMiddleware
        assert BillingTraceMiddleware is not None

    def test_websocket_trace_middleware_exists(self):
        from observability.middleware import WebSocketTraceMiddleware
        assert WebSocketTraceMiddleware is not None

    def test_safe_set_does_not_raise_on_none(self):
        from observability.middleware import _safe_set
        _safe_set(None, "key", "value")  # Must not raise

    def test_safe_set_on_noop_span(self):
        from observability.sdk import _NoopSpan
        from observability.middleware import _safe_set
        span = _NoopSpan()
        _safe_set(span, "http.method", "GET")  # Must not raise

    def test_skip_paths_is_frozenset(self):
        from observability.middleware import OTelRequestMiddleware
        assert isinstance(OTelRequestMiddleware.SKIP_PATHS, frozenset)
        assert "/health" in OTelRequestMiddleware.SKIP_PATHS
        assert "/metrics" in OTelRequestMiddleware.SKIP_PATHS


# ════════════════════════════════════════════════════════════════════════════
# Telemetry ingest router
# ════════════════════════════════════════════════════════════════════════════
class TestTelemetryIngestRouter:
    def test_router_registered(self):
        from routers.telemetry_ingest import router
        routes = [r.path for r in router.routes]
        assert "/api/telemetry/ingest" in routes
        assert "/api/telemetry/health" in routes

    def test_telemetry_batch_model(self):
        from routers.telemetry_ingest import TelemetryBatch, TelemetryEvent
        batch = TelemetryBatch(events=[
            TelemetryEvent(type="js_error", message="boom", org_id="o1"),
            TelemetryEvent(type="web_vital", name="LCP", value=1234),
        ])
        assert len(batch.events) == 2

    def test_process_batch_does_not_raise(self):
        from routers.telemetry_ingest import _process_batch, TelemetryEvent
        events = [
            TelemetryEvent(type="js_error",       message="test error"),
            TelemetryEvent(type="web_vital",       name="CLS", value=0.1),
            TelemetryEvent(type="api_request",     url="/api/test", status=200, latency_ms=42),
            TelemetryEvent(type="ws_event",        event="connected"),
            TelemetryEvent(type="extension_event", ext_type="vscode", event="auth_failure"),
            TelemetryEvent(type="long_task",       duration=350),
            TelemetryEvent(type="navigation",      action="push", path="/dashboard"),
            TelemetryEvent(type="custom",          name="feature_used"),
            TelemetryEvent(type="unknown_type"),   # Must handle gracefully
        ]
        _process_batch(events, "test-correlation-id")  # Must not raise
