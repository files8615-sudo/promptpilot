"""Prometheus metrics and helpers for the AI pipeline.

Cardinality rules
-----------------
* NEVER add request_id, user_id, tenant_id, or trace_id as label dimensions --
  these create unbounded time-series growth and will OOM Prometheus.
* Safe label dimensions: model, route, outcome, provider, stage, plan_tier, action, mode.
* Move per-request detail to structured log lines / OpenTelemetry traces.
"""
from prometheus_client import Counter, Gauge, Histogram
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST, REGISTRY
from typing import Optional
import logging
import time

logger = logging.getLogger(__name__)

def _safe_metric(ctor, *args, **kwargs):
    name = args[0] if args else kwargs.get('name')
    try:
        return ctor(*args, **kwargs)
    except ValueError:
        # metric already registered -- return a noop-like wrapper
        class _NoopMetric:
            def __init__(self, name):
                self._name = name

            def labels(self, *a, **k):
                return self

            def observe(self, *a, **k):
                return None

            def inc(self, *a, **k):
                return None

            def set(self, *a, **k):
                return None

        return _NoopMetric(name)


def classify_zero_trust_route(path: str) -> str:
    if path.startswith("/ws/"):
        return "websocket"
    if path.startswith("/internal/"):
        return "internal"
    if path.startswith("/api/payments/webhook/") or path.startswith("/api/billing/webhook/"):
        return "webhook"
    if path in {"/", "/health", "/healthz", "/ready", "/readyz", "/metrics", "/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect", "/favicon.ico", "/internal/metrics", "/api/internal/metrics", "/api/payments/health", "/api/billing/plans", "/billing/plans"}:
        return "public"
    if path.startswith("/api/internal/"):
        return "internal_service"
    return "api"


ZERO_TRUST_REJECTIONS_TOTAL = _safe_metric(
    Counter,
    "zero_trust_rejections_total",
    "Total zero-trust request rejections",
    ["reason", "route_kind"],
)

ZERO_TRUST_SPIFFE_FAILURES_TOTAL = _safe_metric(
    Counter,
    "zero_trust_spiffe_validation_failures_total",
    "SPIFFE validation failures",
    ["route_kind"],
)

ZERO_TRUST_REPLAY_ATTEMPTS_TOTAL = _safe_metric(
    Counter,
    "zero_trust_replay_attempts_total",
    "Replay attempts rejected by zero-trust auth",
    ["auth_type"],
)

ZERO_TRUST_SIGNATURE_MISMATCH_TOTAL = _safe_metric(
    Counter,
    "zero_trust_signature_mismatch_total",
    "HMAC signature mismatches",
    ["route_kind"],
)

ZERO_TRUST_AUTH_LATENCY_SECONDS = _safe_metric(
    Histogram,
    "zero_trust_auth_latency_seconds",
    "Zero-trust middleware auth latency in seconds",
    ["decision", "route_kind"],
    buckets=(0.001, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0),
)

ZERO_TRUST_SERVICE_JWT_VALIDATION_TOTAL = _safe_metric(
    Counter,
    "zero_trust_service_jwt_validation_total",
    "Service JWT-SVID validation attempts by result and reason",
    ["result", "reason"],
)

ZERO_TRUST_SPIRE_AVAILABILITY_TOTAL = _safe_metric(
    Counter,
    "zero_trust_spire_availability_total",
    "SPIRE workload API availability observations",
    ["status"],
)

ZERO_TRUST_PRIVILEGE_ESCALATION_ATTEMPTS_TOTAL = _safe_metric(
    Counter,
    "zero_trust_privilege_escalation_attempts_total",
    "Rejected zero-trust privilege escalation attempts",
    ["reason", "route_kind"],
)


def record_zero_trust_rejection(reason: str, path: str) -> None:
    ZERO_TRUST_REJECTIONS_TOTAL.labels(reason=reason, route_kind=classify_zero_trust_route(path)).inc()


def record_zero_trust_spiffe_failure(path: str) -> None:
    ZERO_TRUST_SPIFFE_FAILURES_TOTAL.labels(route_kind=classify_zero_trust_route(path)).inc()


def record_zero_trust_replay_attempt(auth_type: str) -> None:
    ZERO_TRUST_REPLAY_ATTEMPTS_TOTAL.labels(auth_type=auth_type).inc()


def record_zero_trust_signature_mismatch(path: str) -> None:
    ZERO_TRUST_SIGNATURE_MISMATCH_TOTAL.labels(route_kind=classify_zero_trust_route(path)).inc()


def observe_zero_trust_auth_latency(seconds: float, decision: str, path: str) -> None:
    ZERO_TRUST_AUTH_LATENCY_SECONDS.labels(decision=decision, route_kind=classify_zero_trust_route(path)).observe(seconds)


def record_zero_trust_service_jwt_validation(result: str, reason: str) -> None:
    ZERO_TRUST_SERVICE_JWT_VALIDATION_TOTAL.labels(result=result, reason=reason).inc()


def record_zero_trust_spire_availability(status: str) -> None:
    ZERO_TRUST_SPIRE_AVAILABILITY_TOTAL.labels(status=status).inc()


def record_zero_trust_privilege_escalation(reason: str, path: str) -> None:
    ZERO_TRUST_PRIVILEGE_ESCALATION_ATTEMPTS_TOTAL.labels(
        reason=reason,
        route_kind=classify_zero_trust_route(path),
    ).inc()


# ── Core request counter (LOW-CARDINALITY labels only) ───────────────────
# Labels: model, route, outcome
# NEVER add request_id / user_id / tenant_id here.
HTTP_REQUESTS_TOTAL = _safe_metric(
    Counter,
    "http_requests_total",
    "Total HTTP requests processed",
    ["model", "route", "outcome"],
)

# Latency histograms per stage (seconds)
REQUEST_DURATION = _safe_metric(Histogram, "request_duration_seconds", "Request duration seconds", ["stage"])
LLM_LATENCY = _safe_metric(Histogram, "llm_call_duration_seconds", "LLM call duration seconds", ["provider", "model"])

# Token usage
LLM_TOKENS = _safe_metric(Counter, "llm_tokens_total", "Total tokens used by LLM calls", ["provider", "model", "call_type"])

# Cost estimation
LLM_COST_USD = _safe_metric(Counter, "llm_cost_usd_total", "Estimated USD cost for LLM calls", ["provider", "model"])

# Custom metrics
PROMPT_SCORE = _safe_metric(Histogram, "prompt_score", "Prompt score computed during evaluation", buckets=[0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
OPTIMIZATION_ITERATIONS = _safe_metric(Counter, "optimization_iterations_total", "Number of optimization iterations")
FAILURE_COUNT = _safe_metric(Counter, "pipeline_failures_total", "Number of failed pipeline steps", ["stage"])
# Dynamic optimization triggers
DYNAMIC_OPTIMIZATIONS = _safe_metric(Counter, "dynamic_optimizations_total", "Number of dynamic optimization actions taken", ["action"])

# ── v2.4.0 Observability Metrics ─────────────────────────────────────────
# Semantic Cache
SEM_CACHE_HITS = _safe_metric(Counter, "sem_cache_hit_total", "Semantic cache hits", ["mode", "plan_tier"])
SEM_CACHE_MISSES = _safe_metric(Counter, "sem_cache_miss_total", "Semantic cache misses", ["mode", "plan_tier"])

# Quality Gate
QUALITY_GATE_FAILURES = _safe_metric(Counter, "quality_gate_failed_total", "Requests below quality gate", ["mode"])

# Safety
SAFETY_PHASE2_OPEN = _safe_metric(Gauge, "safety_phase2_circuit_open", "1 if safety LLM circuit is OPEN")

# Dead Letter Queue
DLQ_DEPTH = _safe_metric(Gauge, "prompt_dlq_depth", "Dead letter queue depth")

# Budget
BUDGET_SUPPRESSIONS = _safe_metric(Counter, "budget_suppression_total", "Requests suppressed by budget gate", ["action", "plan"])

# Adaptive Routing
ADAPTIVE_WEIGHTS = _safe_metric(Gauge, "adaptive_routing_weight", "Current routing weight", ["shift_direction"])

# Pipeline optimization skip
OPTIMIZER_SKIPPED = _safe_metric(Counter, "optimizer_skipped_total", "Requests where optimizer was skipped", ["reason"])

# ── v2.5.0 Correlated Observability Metrics ──────────────────────────────
# User feedback
USER_FEEDBACK_NEGATIVE = _safe_metric(Counter, "user_feedback_negative_total", "Negative user feedback events", ["mode"])

# Cache hit rate (set periodically as ratio)
CACHE_HIT_RATE = _safe_metric(Gauge, "sem_cache_hit_rate", "Semantic cache hit rate (0.0–1.0)", ["plan_tier"])

# Quality vs budget correlation -- ratio \in [0,1]. Low = budget is hurting quality.
QUALITY_BUDGET_RATIO = _safe_metric(Gauge, "quality_vs_budget_ratio", "Quality preserved after budget optimization")

# Decision trace counters
DECISION_ROUTER_APPLIED = _safe_metric(Counter, "decision_router_applied_total", "Router decision applied", ["reason"])
DECISION_CACHE_HIT = _safe_metric(Counter, "decision_cache_hit_total", "Decision trace: cache hit", ["intent_match"])
DECISION_FALLBACK_USED = _safe_metric(Counter, "decision_fallback_used_total", "Fallback model used")

# Coherence validator
COHERENCE_ADJUSTMENTS = _safe_metric(Counter, "coherence_adjustment_total", "Coherence validator corrections", ["action"])
COHERENCE_BLOCKED = _safe_metric(Counter, "coherence_blocked_total", "Cascading degradation blocked")

# Compression metrics (v2.5.0)
COMPRESSION_RATIO_HISTOGRAM = _safe_metric(Histogram, "compression_ratio", "Prompt compression ratio", ["mode"],
                                           buckets=[0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0])

# Task 3.8 -- Metrics scrape self-check
METRICS_LAST_SCRAPE_TS = _safe_metric(Gauge, "metrics_last_scrape_timestamp_seconds", "Unix timestamp of last Prometheus scrape")

# Webhook Telemetry (moved to routers/billing.py)



def observe_request_duration(stage: str, seconds: float) -> None:
    REQUEST_DURATION.labels(stage=stage).observe(seconds)


def observe_llm_call(
    provider: str,
    model: str,
    tokens: int,
    duration_s: float,
    cost_usd: Optional[float] = None,
    call_type: str = "call",
    route: str = "unknown",
    outcome: str = "success",
) -> None:
    """Record an LLM call.

    NOTE: Do NOT pass request_id or user_id -- use structured logs for per-request detail.
    Labels kept to low-cardinality dimensions only: provider, model, call_type.
    """
    LLM_LATENCY.labels(provider=provider, model=model).observe(duration_s)
    LLM_TOKENS.labels(provider=provider, model=model, call_type=call_type).inc(tokens or 0)
    if cost_usd:
        LLM_COST_USD.labels(provider=provider, model=model).inc(cost_usd)
    # Also roll up into the unified request counter
    HTTP_REQUESTS_TOTAL.labels(model=model, route=route, outcome=outcome).inc()


def record_http_request(
    model: str,
    route: str,
    outcome: str,
) -> None:
    """Increment the unified HTTP request counter.

    Parameters
    ----------
    model   : Model identifier (e.g. "gpt-4o", "claude-3-5-sonnet", "unknown").
    route   : API route (e.g. "/v1/analyze", "/v1/batch").  Trim path params.
    outcome : One of: "success", "error", "timeout", "budget_exceeded", "rate_limited".

    IMPORTANT: Never pass user_id, request_id, or tenant_id as any parameter here.
    Log those fields as structured log entries instead.
    """
    HTTP_REQUESTS_TOTAL.labels(
        model=model or "unknown",
        route=route or "unknown",
        outcome=outcome or "unknown",
    ).inc()


def increment_optimization_iteration(request_id: str = "") -> None:
    """Increment optimization iteration counter. request_id is accepted but NOT used as a label."""
    OPTIMIZATION_ITERATIONS.inc()


def set_prompt_score(score: float, request_id: str = "") -> None:
    """Record prompt score. request_id accepted but NOT used as label."""
    PROMPT_SCORE.observe(score)


def increment_failure(stage: str) -> None:
    FAILURE_COUNT.labels(stage=stage).inc()


def increment_dynamic_optimization(action: str, tenant_id: str = "", request_id: str = "") -> None:
    """Increment dynamic optimization counter.
    tenant_id / request_id accepted for call-site compatibility but are NOT used as Prometheus labels.
    Log them as structured fields instead.
    """
    if tenant_id or request_id:
        logger.debug(
            "dynamic_optimization action=%s tenant=%s request_id=%s",
            action, tenant_id or "N/A", request_id or "N/A",
        )
    DYNAMIC_OPTIMIZATIONS.labels(action=action).inc()


def record_decision_trace(trace: dict) -> None:
    """Emit Prometheus counters from a decision trace dict."""
    try:
        if trace.get("router_applied"):
            DECISION_ROUTER_APPLIED.labels(reason=str(trace.get("router_reason", "unknown"))).inc()
        if trace.get("cache_hit"):
            DECISION_CACHE_HIT.labels(intent_match=str(trace.get("intent_match", False))).inc()
        if trace.get("fallback_used"):
            DECISION_FALLBACK_USED.inc()
        if trace.get("coherence_action"):
            COHERENCE_ADJUSTMENTS.labels(action=trace["coherence_action"]).inc()
    except Exception as exc:
        logger.warning("record_decision_trace: failed to emit metric: %s", exc)


def update_quality_budget_ratio(quality_score: float, max_quality: float = 10.0) -> None:
    """Update the quality-vs-budget gauge. Accepts current quality score out of max."""
    try:
        ratio = min(1.0, max(0.0, quality_score / max(max_quality, 1.0)))
        QUALITY_BUDGET_RATIO.set(round(ratio, 4))
    except Exception:
        pass


def update_cache_hit_rate(hits: int, total: int, plan_tier: str = "all") -> None:
    """Update the cache hit rate gauge."""
    try:
        rate = hits / max(total, 1)
        CACHE_HIT_RATE.labels(plan_tier=plan_tier).set(round(rate, 4))
    except Exception:
        pass


def metrics_endpoint():
    # Task 3.8: Record scrape timestamp for staleness detection
    METRICS_LAST_SCRAPE_TS.set(time.time())
    return generate_latest(), CONTENT_TYPE_LATEST
