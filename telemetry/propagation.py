"""
telemetry/propagation.py
────────────────────────
End-to-end W3C TraceContext propagation for the full request chain:

  Chrome Extension  ─->  API (FastAPI)  ─->  ARQ Worker  ─->  LLM Provider
        │                    │                  │
   injects           extracts + spans      extracts + spans
  traceparent        for DB, Redis          for LLM call

The single trace ID flows through every hop so Jaeger/Tempo shows a
complete waterfall from the browser click to the LLM response.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

try:
    from opentelemetry import trace, context
    from opentelemetry.propagate import inject, extract
    from opentelemetry.propagators.b3 import B3MultiFormat
    from opentelemetry.trace import SpanKind, StatusCode
    from opentelemetry.semconv.trace import SpanAttributes
    _OTEL_AVAILABLE = True
except ImportError:
    _OTEL_AVAILABLE = False


# ── Carrier helpers (W3C + B3 dual propagation) ──────────────────

def inject_headers(headers: Dict[str, str]) -> Dict[str, str]:
    """Inject current trace context into outgoing HTTP headers (W3C traceparent + B3).

    Call this before every outbound HTTP request so the downstream
    service can continue the trace:
        headers = inject_headers({})
        await httpx.post(url, headers=headers)
    """
    if not _OTEL_AVAILABLE:
        return headers
    try:
        inject(headers)
    except Exception as exc:
        logger.debug("trace inject failed: %s", exc)
    return headers


def extract_context(headers: Dict[str, str]) -> Any:
    """Extract trace context from incoming HTTP headers.

    Call this at the top of every handler so child spans are linked:
        ctx = extract_context(dict(request.headers))
        token = attach(ctx)
    """
    if not _OTEL_AVAILABLE:
        return None
    try:
        return extract(headers)
    except Exception:
        return None


# ── LLM provider span ────────────────────────────────────────────

class LLMSpan:
    """Context manager that wraps a single LLM provider call in a span.

    Records: model, provider, token counts, latency, cost, and any error.
    Injects traceparent into the outgoing headers so the LLM provider
    (if it supports OTel) can correlate its own traces.

    Usage::

        async with LLMSpan("groq", "llama3-70b", tenant_id=tid) as span:
            result = await groq_client.complete(prompt, headers=span.outbound_headers)
            span.record_tokens(prompt_tokens=100, completion_tokens=80)
            span.record_cost(0.0003)
    """

    def __init__(self, provider: str, model: str, tenant_id: str = "unknown"):
        self.provider = provider
        self.model = model
        self.tenant_id = tenant_id
        self.outbound_headers: Dict[str, str] = {}
        self._span: Any = None
        self._start: float = 0.0
        self._tracer = _get_tracer()

    async def __aenter__(self) -> "LLMSpan":
        self._start = time.perf_counter()
        if self._tracer and _OTEL_AVAILABLE:
            self._span = self._tracer.start_span(
                f"llm.{self.provider}.complete",
                kind=SpanKind.CLIENT,
            )
            self._span.set_attribute("llm.provider", self.provider)
            self._span.set_attribute("llm.model", self.model)
            self._span.set_attribute("tenant.id", self.tenant_id)
            self._span.set_attribute(SpanAttributes.RPC_SERVICE, "llm-provider")
            # Propagate trace into outbound LLM call headers
            ctx = trace.set_span_in_context(self._span)
            inject(self.outbound_headers, context=ctx)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        latency_ms = (time.perf_counter() - self._start) * 1000
        if self._span:
            self._span.set_attribute("llm.latency_ms", round(latency_ms, 2))
            if exc_type:
                self._span.set_status(StatusCode.ERROR, str(exc_val))
                self._span.record_exception(exc_val)
            else:
                self._span.set_status(StatusCode.OK)
            self._span.end()
        return False

    def record_tokens(self, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
        if self._span:
            self._span.set_attribute("llm.prompt_tokens", prompt_tokens)
            self._span.set_attribute("llm.completion_tokens", completion_tokens)
            self._span.set_attribute("llm.total_tokens", prompt_tokens + completion_tokens)

    def record_cost(self, cost_usd: float) -> None:
        if self._span:
            self._span.set_attribute("llm.cost_usd", round(cost_usd, 8))


# ── Database query span ──────────────────────────────────────────

class DBSpan:
    """Wraps a SQLAlchemy/asyncpg call in a span with the query text.

    Usage::

        async with DBSpan("SELECT * FROM cost_ledger WHERE tenant_id=:tid") as span:
            result = await session.execute(query, {"tid": tenant_id})
    """

    def __init__(self, statement: str, db_name: str = "prompt_intel"):
        self.statement = statement[:1000]  # truncate for safety
        self.db_name = db_name
        self._span: Any = None
        self._start: float = 0.0
        self._tracer = _get_tracer()

    async def __aenter__(self) -> "DBSpan":
        self._start = time.perf_counter()
        if self._tracer and _OTEL_AVAILABLE:
            self._span = self._tracer.start_span(
                "db.query",
                kind=SpanKind.CLIENT,
            )
            self._span.set_attribute(SpanAttributes.DB_SYSTEM, "postgresql")
            self._span.set_attribute(SpanAttributes.DB_NAME, self.db_name)
            self._span.set_attribute(SpanAttributes.DB_STATEMENT, self.statement)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        latency_ms = (time.perf_counter() - self._start) * 1000
        if self._span:
            self._span.set_attribute("db.latency_ms", round(latency_ms, 2))
            if exc_type:
                self._span.set_status(StatusCode.ERROR, str(exc_val))
                self._span.record_exception(exc_val)
            else:
                self._span.set_status(StatusCode.OK)
            self._span.end()
        return False


# ── Redis operation span ─────────────────────────────────────────

class RedisSpan:
    """Wraps a Redis command in a span.

    Usage::

        async with RedisSpan("ZADD", "semantic_cache") as span:
            await redis.zadd(key, {entry: score})
    """

    def __init__(self, command: str, key: str = ""):
        self.command = command
        self.key = key
        self._span: Any = None
        self._start: float = 0.0
        self._tracer = _get_tracer()

    async def __aenter__(self) -> "RedisSpan":
        self._start = time.perf_counter()
        if self._tracer and _OTEL_AVAILABLE:
            self._span = self._tracer.start_span(
                f"redis.{self.command.lower()}",
                kind=SpanKind.CLIENT,
            )
            self._span.set_attribute(SpanAttributes.DB_SYSTEM, "redis")
            self._span.set_attribute("db.redis.command", self.command)
            if self.key:
                # Truncate key to avoid high-cardinality attribute values
                self._span.set_attribute("db.redis.key_prefix", self.key[:64])
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        latency_ms = (time.perf_counter() - self._start) * 1000
        if self._span:
            self._span.set_attribute("redis.latency_ms", round(latency_ms, 2))
            if exc_type:
                self._span.set_status(StatusCode.ERROR, str(exc_val))
            else:
                self._span.set_status(StatusCode.OK)
            self._span.end()
        return False


# ── ARQ worker span (cross-process trace continuation) ───────────

def start_worker_span(job_name: str, trace_headers: Dict[str, str]) -> Any:
    """Start a span inside an ARQ worker, linked to the originating API trace.

    The API must serialise inject_headers({}) into the job payload.
    The worker deserialises them and calls this to continue the trace:

        # In API (enqueue):
        headers = inject_headers({})
        await redis.enqueue_job("process_prompt", payload=..., trace_headers=headers)

        # In worker (consume):
        span = start_worker_span("process_prompt", job.kwargs.get("trace_headers", {}))
        try:
            ...
        finally:
            span.end()
    """
    if not _OTEL_AVAILABLE:
        return _NoopSpan()
    tracer = _get_tracer()
    if not tracer:
        return _NoopSpan()
    parent_ctx = extract_context(trace_headers)
    ctx = context.attach(parent_ctx) if parent_ctx else None
    span = tracer.start_span(
        f"worker.{job_name}",
        kind=SpanKind.CONSUMER,
    )
    span.set_attribute("messaging.system", "redis")
    span.set_attribute("messaging.operation", "process")
    span.set_attribute("worker.job", job_name)
    return span


class _NoopSpan:
    def end(self): pass
    def set_attribute(self, *a, **k): pass
    def set_status(self, *a, **k): pass
    def record_exception(self, *a, **k): pass


def _get_tracer() -> Optional[Any]:
    if not _OTEL_AVAILABLE:
        return None
    try:
        from telemetry.tracing import get_tracer
        return get_tracer()
    except Exception:
        return None
