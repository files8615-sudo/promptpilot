"""
Observability -- Phase 6.2 (Full upgrade)

Replaces the 34-line stub with complete RED metrics + cost + queue wait.

Metrics tracked:
- http_request_duration_seconds  (histogram, p95/p99 SLO)
- llm_call_duration_seconds      (histogram, by provider+model)
- llm_cost_usd_total             (counter, by provider+tier+user_plan)
- queue_wait_seconds             (histogram, by queue_name)
- rate_limit_rejections_total    (counter, by user_plan)
- cache_hits_total / cache_misses_total (counter)
- active_ws_connections          (gauge)
- circuit_breaker_state          (gauge, 0=closed 1=open 2=half-open)

All metrics include trace_id in log fields but NOT in Prometheus labels
(high cardinality labels kill Prometheus performance).
"""
from __future__ import annotations

import random
import logging
import time
from typing import Any

from prometheus_client import Counter, Gauge, Histogram, REGISTRY

logger = logging.getLogger(__name__)


def _lookup_registered_collector(metric_name: str):
    collectors = getattr(REGISTRY, "_names_to_collectors", {})
    collector = collectors.get(metric_name)
    if collector is not None:
        return collector
    if metric_name.endswith("_total"):
        return collectors.get(metric_name[:-6])
    return None


def get_or_create_counter(name: str, documentation: str, labelnames=()):
    existing = _lookup_registered_collector(name)
    if existing is not None:
        return existing
    try:
        return Counter(name, documentation, labelnames)
    except ValueError as exc:
        if "Duplicated timeseries" not in str(exc):
            raise
        existing = _lookup_registered_collector(name)
        if existing is not None:
            return existing
        raise


def get_or_create_gauge(name: str, documentation: str, labelnames=()):
    existing = _lookup_registered_collector(name)
    if existing is not None:
        return existing
    try:
        return Gauge(name, documentation, labelnames)
    except ValueError as exc:
        if "Duplicated timeseries" not in str(exc):
            raise
        existing = _lookup_registered_collector(name)
        if existing is not None:
            return existing
        raise


def get_or_create_histogram(name: str, documentation: str, labelnames=(), buckets=None):
    existing = _lookup_registered_collector(name)
    if existing is not None:
        return existing
    kwargs = {"buckets": buckets} if buckets is not None else {}
    try:
        return Histogram(name, documentation, labelnames, **kwargs)
    except ValueError as exc:
        if "Duplicated timeseries" not in str(exc):
            raise
        existing = _lookup_registered_collector(name)
        if existing is not None:
            return existing
        raise

# ── RED Metrics ────────────────────────────────────────────────

HTTP_REQUEST_DURATION = get_or_create_histogram(
    "http_request_duration_seconds",
    "End-to-end HTTP request latency",
    ["method", "endpoint", "status_class"],
    buckets=(0.05, 0.1, 0.25, 0.5, 0.9, 1.5, 3.0, 10.0),
)

HTTP_REQUEST_ERRORS = get_or_create_counter(
    "http_request_errors_total",
    "Total HTTP error responses",
    ["method", "endpoint", "status_code"],
)

# ── LLM Metrics ───────────────────────────────────────────────

LLM_CALL_DURATION = get_or_create_histogram(
    "llm_call_duration_seconds",
    "LLM API call latency (full round-trip)",
    ["provider", "model", "tier"],
    buckets=(0.1, 0.3, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0),
)

LLM_TTFT = get_or_create_histogram(
    "llm_time_to_first_token_seconds",
    "Time from request start to first token received",
    ["provider", "model"],
    buckets=(0.05, 0.1, 0.2, 0.4, 0.8, 1.5, 3.0),
)

LLM_COST_USD = get_or_create_counter(
    "llm_cost_usd_total",
    "Total LLM spend in USD (label cardinality: provider+tier+plan only)",
    ["provider", "tier", "user_plan"],
)

LLM_TOKEN_COUNT = get_or_create_counter(
    "llm_tokens_total",
    "Total LLM tokens used",
    ["provider", "model", "token_type"],  # token_type: input | output
)

LLM_ERRORS = get_or_create_counter(
    "llm_errors_total",
    "LLM call errors by type",
    ["provider", "model", "error_type"],
)

LLM_CACHE_HITS = get_or_create_counter(
    "llm_cache_hits_total",
    "LLM response cache hits",
    ["mode"],
)

LLM_CACHE_MISSES = get_or_create_counter(
    "llm_cache_misses_total",
    "LLM response cache misses",
    ["mode"],
)

# ── Queue Metrics ──────────────────────────────────────────────

QUEUE_WAIT_SECONDS = get_or_create_histogram(
    "queue_wait_seconds",
    "Time from job enqueue to job start",
    ["queue_name"],
    buckets=(0.01, 0.05, 0.1, 0.5, 1.0, 5.0, 30.0, 120.0),
)

QUEUE_DEPTH = get_or_create_gauge(
    "queue_depth",
    "Current number of jobs waiting in queue",
    ["queue_name"],
)

# ── Security Metrics ───────────────────────────────────────────

SECURITY_EVENTS = get_or_create_counter(
    "security_events_total",
    "Security-related events (auth failures, suspicious IPs, validation errors)",
    ["event_type", "severity"],
)

# ── Rate Limit Metrics ─────────────────────────────────────────

RATE_LIMIT_REJECTIONS = get_or_create_counter(
    "rate_limit_rejections_total",
    "Requests rejected by distributed rate limiter",
    ["user_plan", "scope"],
)

ADMISSION_REJECTIONS = get_or_create_counter(
    "admission_gate_rejections_total",
    "Requests rejected by admission gate (token bucket)",
    [],
)

# ── Cost Guardrail Metrics ─────────────────────────────────────

COST_GUARDRAIL_DOWNGRADES = get_or_create_counter(
    "cost_guardrail_downgrades_total",
    "LLM model downgrades triggered by cost guardrail",
    ["from_tier", "to_tier", "reason"],
)

# ── Infrastructure Metrics ─────────────────────────────────────

ACTIVE_WS_CONNECTIONS = get_or_create_gauge(
    "active_ws_connections",
    "Currently active WebSocket connections",
)

CIRCUIT_BREAKER_STATE = get_or_create_gauge(
    "circuit_breaker_state",
    "Circuit breaker state: 0=CLOSED, 1=OPEN, 2=HALF_OPEN",
    ["provider"],
)

CONCURRENCY_ACTIVE_REQUESTS = get_or_create_gauge(
    "concurrency_active_requests",
    "Global active HTTP requests (from Redis counter)",
)

CONCURRENCY_ACTIVE_LLM = get_or_create_gauge(
    "concurrency_active_llm_calls",
    "Global active LLM API calls (from Redis counter)",
)


# ── Helper functions ───────────────────────────────────────────

def record_llm_call(
    provider: str,
    model: str,
    tier: str,
    duration_s: float,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float,
    user_plan: str = "free",
    ttft_s: float = 0.0,
    error: str = "",
) -> None:
    """Record all metrics for a completed LLM call."""
    LLM_CALL_DURATION.labels(provider=provider, model=model, tier=tier).observe(duration_s)
    if ttft_s > 0:
        LLM_TTFT.labels(provider=provider, model=model).observe(ttft_s)
    if input_tokens > 0:
        LLM_TOKEN_COUNT.labels(provider=provider, model=model, token_type="input").inc(input_tokens)
    if output_tokens > 0:
        LLM_TOKEN_COUNT.labels(provider=provider, model=model, token_type="output").inc(output_tokens)
    if cost_usd > 0:
        LLM_COST_USD.labels(provider=provider, tier=tier, user_plan=user_plan).inc(cost_usd)
    if error:
        error_type = error[:40]  # cap label cardinality
        LLM_ERRORS.labels(provider=provider, model=model, error_type=error_type).inc()


def record_http_request(
    method: str,
    endpoint: str,
    status_code: int,
    duration_s: float,
) -> None:
    """Record HTTP request metrics."""
    status_class = f"{status_code // 100}xx"
    HTTP_REQUEST_DURATION.labels(
        method=method,
        endpoint=endpoint,
        status_class=status_class,
    ).observe(duration_s)
    if status_code >= 400:
        HTTP_REQUEST_ERRORS.labels(
            method=method,
            endpoint=endpoint,
            status_code=str(status_code),
        ).inc()


def record_cache_hit(mode: str = "auto") -> None:
    LLM_CACHE_HITS.labels(mode=mode).inc()


def record_cache_miss(mode: str = "auto") -> None:
    LLM_CACHE_MISSES.labels(mode=mode).inc()


def record_rate_limit_rejection(user_plan: str = "free", scope: str = "api") -> None:
    RATE_LIMIT_REJECTIONS.labels(user_plan=user_plan, scope=scope).inc()
    record_security_event("rate_limit_exceeded", severity="low")

def record_security_event(event_type: str, severity: str = "high") -> None:
    SECURITY_EVENTS.labels(event_type=event_type, severity=severity).inc()


def record_cost_downgrade(from_tier: str, to_tier: str, reason: str) -> None:
    COST_GUARDRAIL_DOWNGRADES.labels(
        from_tier=from_tier,
        to_tier=to_tier,
        reason=reason[:40],
    ).inc()


# ── Sampling helpers (kept from original) ─────────────────────

def should_sample(rate: float) -> bool:
    if rate >= 1.0:
        return True
    if rate <= 0.0:
        return False
    return random.random() < rate


def request_log_sample_rate(status_code: int) -> float:
    if status_code >= 400:
        return 1.0
    return 0.10


def pipeline_trace_sample_rate() -> float:
    return 0.01


def sampled_payload(payload: dict[str, Any], max_items: int = 12) -> dict[str, Any]:
    if len(payload) <= max_items:
        return payload
    out: dict[str, Any] = {}
    for idx, (key, value) in enumerate(payload.items()):
        if idx >= max_items:
            break
        out[key] = value
    return out
