"""
observability/metrics.py
=========================
All Prometheus / OTel metric definitions for PromptPilot Enterprise.

Single source of truth for metric names, descriptions, units, and label sets.
Import and use these in service code to avoid duplicate registrations.
"""
from __future__ import annotations

import os
from typing import Any

from observability.sdk import get_meter

_ENV = os.getenv("ENV", "development")


def _m() -> Any:
    return get_meter()


# ══════════════════════════════════════════════════════════════════
# HTTP
# ══════════════════════════════════════════════════════════════════
def http_requests_total():
    return _m().create_counter(
        "http_requests_total",
        description="Total HTTP requests by method, route, and status",
        unit="1",
    )


def http_request_latency_ms():
    return _m().create_histogram(
        "http_request_latency_ms",
        description="HTTP request latency in milliseconds",
        unit="ms",
    )


def http_active_connections():
    return _m().create_up_down_counter(
        "http_active_connections",
        description="Currently active HTTP connections",
        unit="1",
    )


# ══════════════════════════════════════════════════════════════════
# BILLING & WALLET
# ══════════════════════════════════════════════════════════════════
def billing_events_total():
    return _m().create_counter(
        "billing_events_total",
        description="Billing event counts by type and provider",
        unit="1",
    )


def wallet_balance_usd():
    return _m().create_up_down_counter(
        "wallet_balance_usd",
        description="Current wallet balance in USD (approximate, gauge via up-down counter)",
        unit="USD",
    )


def wallet_debit_usd():
    return _m().create_histogram(
        "wallet_debit_usd",
        description="Wallet debit amounts in USD",
        unit="USD",
    )


def wallet_credit_usd():
    return _m().create_histogram(
        "wallet_credit_usd",
        description="Wallet credit amounts in USD",
        unit="USD",
    )


def billing_reconciliation_drift_usd():
    return _m().create_histogram(
        "billing_reconciliation_drift_usd",
        description="Absolute drift between ledger and wallet at reconciliation time",
        unit="USD",
    )


def billing_worker_lag_seconds():
    return _m().create_histogram(
        "billing_worker_lag_seconds",
        description="Time between billing event creation and processing",
        unit="s",
    )


def invoice_issued_total():
    return _m().create_counter(
        "invoice_issued_total",
        description="Invoices issued by payment provider",
        unit="1",
    )


def reservation_held_total():
    return _m().create_counter(
        "reservation_held_total",
        description="Wallet reservations placed for in-flight inference",
        unit="1",
    )


def reservation_released_total():
    return _m().create_counter(
        "reservation_released_total",
        description="Wallet reservations released (committed or expired)",
        unit="1",
    )


def reservation_orphan_total():
    return _m().create_counter(
        "reservation_orphan_total",
        description="Reservations expired without explicit release",
        unit="1",
    )


# ══════════════════════════════════════════════════════════════════
# LLM PROVIDER ROUTING
# ══════════════════════════════════════════════════════════════════
def llm_requests_total():
    return _m().create_counter(
        "llm_requests_total",
        description="LLM inference requests by provider, model, and routing mode",
        unit="1",
    )


def llm_tokens_total():
    return _m().create_counter(
        "llm_tokens_total",
        description="LLM tokens consumed by type (prompt/completion)",
        unit="1",
    )


def llm_cost_usd():
    return _m().create_histogram(
        "llm_cost_usd",
        description="Per-request LLM cost in USD",
        unit="USD",
    )


def llm_latency_ms():
    return _m().create_histogram(
        "llm_latency_ms",
        description="LLM provider call latency in milliseconds",
        unit="ms",
    )


def llm_first_token_latency_ms():
    return _m().create_histogram(
        "llm_first_token_latency_ms",
        description="Time-to-first-token latency in milliseconds (streaming)",
        unit="ms",
    )


def llm_errors_total():
    return _m().create_counter(
        "llm_errors_total",
        description="LLM provider errors by type",
        unit="1",
    )


def llm_fallback_total():
    return _m().create_counter(
        "llm_fallback_total",
        description="LLM routing fallbacks (primary provider failed)",
        unit="1",
    )


def llm_margin_pct():
    return _m().create_histogram(
        "llm_margin_pct",
        description="Estimated profit margin % per routed request",
        unit="%",
    )


# ══════════════════════════════════════════════════════════════════
# WEBSOCKET
# ══════════════════════════════════════════════════════════════════
def ws_connections_total():
    return _m().create_counter(
        "ws_connections_total",
        description="Total WebSocket connections established",
        unit="1",
    )


def ws_active_connections():
    return _m().create_up_down_counter(
        "ws_active_connections",
        description="Currently active WebSocket connections",
        unit="1",
    )


def ws_reconnects_total():
    return _m().create_counter(
        "ws_reconnects_total",
        description="WebSocket reconnect attempts",
        unit="1",
    )


def ws_messages_total():
    return _m().create_counter(
        "ws_messages_total",
        description="WebSocket messages by direction (rx/tx)",
        unit="1",
    )


def ws_errors_total():
    return _m().create_counter(
        "ws_errors_total",
        description="WebSocket errors by type",
        unit="1",
    )


def ws_session_duration_seconds():
    return _m().create_histogram(
        "ws_session_duration_seconds",
        description="WebSocket session lifetime in seconds",
        unit="s",
    )


# ══════════════════════════════════════════════════════════════════
# REDIS STREAMS
# ══════════════════════════════════════════════════════════════════
def redis_stream_publish_total():
    return _m().create_counter(
        "redis_stream_publish_total",
        description="Events published to Redis Streams",
        unit="1",
    )


def redis_stream_consume_total():
    return _m().create_counter(
        "redis_stream_consume_total",
        description="Events consumed from Redis Streams",
        unit="1",
    )


def redis_stream_lag():
    return _m().create_up_down_counter(
        "redis_stream_consumer_lag",
        description="Consumer group lag (pending messages)",
        unit="1",
    )


def redis_dlq_total():
    return _m().create_counter(
        "redis_dlq_events_total",
        description="Events sent to dead-letter queue",
        unit="1",
    )


# ══════════════════════════════════════════════════════════════════
# CACHE
# ══════════════════════════════════════════════════════════════════
def cache_hits_total():
    return _m().create_counter(
        "cache_hits_total",
        description="Semantic/response cache hits",
        unit="1",
    )


def cache_misses_total():
    return _m().create_counter(
        "cache_misses_total",
        description="Semantic/response cache misses",
        unit="1",
    )


def cache_evictions_total():
    return _m().create_counter(
        "cache_evictions_total",
        description="Cache evictions by cache type",
        unit="1",
    )


def cache_lookup_latency_ms():
    return _m().create_histogram(
        "cache_lookup_latency_ms",
        description="Semantic cache lookup latency in milliseconds",
        unit="ms",
    )


# ══════════════════════════════════════════════════════════════════
# EXTENSIONS
# ══════════════════════════════════════════════════════════════════
def extension_events_total():
    return _m().create_counter(
        "extension_events_total",
        description="Extension (VS Code / Browser) lifecycle events",
        unit="1",
    )


def extension_auth_failures_total():
    return _m().create_counter(
        "extension_auth_failures_total",
        description="Extension authentication failures by type and reason",
        unit="1",
    )


def extension_inference_latency_ms():
    return _m().create_histogram(
        "extension_inference_latency_ms",
        description="Extension-triggered inference latency (end-to-end, ms)",
        unit="ms",
    )


# ══════════════════════════════════════════════════════════════════
# ORG / RBAC
# ══════════════════════════════════════════════════════════════════
def rbac_checks_total():
    return _m().create_counter(
        "rbac_checks_total",
        description="RBAC authorization checks by result (allow/deny)",
        unit="1",
    )


def org_switch_total():
    return _m().create_counter(
        "org_switch_total",
        description="Org context switch events",
        unit="1",
    )


# ══════════════════════════════════════════════════════════════════
# REPLAY EVENTS
# ══════════════════════════════════════════════════════════════════
def replay_events_total():
    return _m().create_counter(
        "replay_events_total",
        description="Audit log replay events processed",
        unit="1",
    )


def replay_anomalies_total():
    return _m().create_counter(
        "replay_anomalies_total",
        description="Detected anomalies during replay audit",
        unit="1",
    )


# ══════════════════════════════════════════════════════════════════
# AI BEHAVIOR ANALYTICS / ANOMALY DETECTION
# ══════════════════════════════════════════════════════════════════
def ai_behavior_events_total():
    return _m().create_counter(
        "ai_behavior_events_total",
        description="AI behavior events by type and outcome",
        unit="1",
    )


def ai_behavior_quality_score():
    return _m().create_histogram(
        "ai_behavior_quality_score",
        description="Prompt/output quality score used for behavior analytics",
        unit="score",
    )


def ai_policy_violations_total():
    return _m().create_counter(
        "ai_policy_violations_total",
        description="AI policy violations by severity and category",
        unit="1",
    )


def ai_anomaly_score():
    return _m().create_up_down_counter(
        "ai_anomaly_score",
        description="Current anomaly score for AI runtime signals",
        unit="1",
    )


def ai_anomaly_events_total():
    return _m().create_counter(
        "ai_anomaly_events_total",
        description="Detected anomaly events by metric and severity",
        unit="1",
    )


def execution_lineage_events_total():
    return _m().create_counter(
        "execution_lineage_events_total",
        description="Execution lineage events persisted for replay",
        unit="1",
    )
