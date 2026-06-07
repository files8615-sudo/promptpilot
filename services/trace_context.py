"""
Trace Context -- v2.0 (Unified Propagation)

Single source of truth for trace_id throughout the system.

Architecture
------------
  - Python `contextvars.ContextVar` holds the current trace_id per
    async task. No thread-local hacks; works correctly with asyncio.
  - `TraceContextMiddleware` seeds from incoming headers:
        X-Trace-Id        (simple proprietary)
        traceparent       (W3C format -- extracts trace-id segment)
  - If neither header present, a new UUID v4 is generated.
  - `get_trace_id()` is safe to call from anywhere in a request context.
  - `bind_trace_logger(logger)` returns a LoggerAdapter that adds
    trace_id to every log record automatically.
  - `inject_trace_response(response, trace_id)` adds X-Trace-Id to
    outgoing responses.

Usage
-----
    # In any service / worker:
    from services.trace_context import get_trace_id, bind_trace_logger

    logger = bind_trace_logger(logging.getLogger(__name__))

    async def do_work():
        trace_id = get_trace_id()  # always correct within a request
        logger.info("doing work")  # auto-includes trace_id

    # In FastAPI route to add header to response:
    from services.trace_context import inject_trace_response
    inject_trace_response(response, get_trace_id())

    # For cost ledger / audit logs:
    from services.trace_context import get_trace_id
    entry = CostLedgerEntry(..., trace_id=get_trace_id(), ...)
"""
from __future__ import annotations

import logging
import uuid
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

TraceEvent = dict[str, Any]

# ── ContextVar ─────────────────────────────────────────────────
_TRACE_ID: ContextVar[str] = ContextVar("trace_id", default="")
_REQUEST_ID: ContextVar[str] = ContextVar("request_id", default="")
_USER_ID: ContextVar[str] = ContextVar("trace_user_id", default="")
_TENANT_ID: ContextVar[str] = ContextVar("trace_tenant_id", default="")
_TRACE_CONTEXT: ContextVar[Optional["TraceContext"]] = ContextVar("trace_context", default=None)

TRACE_HEADER = "X-Trace-Id"
W3C_TRACEPARENT = "traceparent"
TRACE_CONTEXT_FIELDS = ("trace_id", "request_id", "user_id", "tenant_id")


def get_trace_id() -> str:
    """
    Return the trace_id for the current async context.
    Guaranteed to be non-empty -- generates a new UUID if none is set.
    """
    tid = _TRACE_ID.get("")
    if not tid:
        tid = _new_trace_id()
        _TRACE_ID.set(tid)
    return tid


def set_trace_id(trace_id: str) -> None:
    """Explicitly set the trace_id for the current async context."""
    _TRACE_ID.set(trace_id)


def set_request_id(request_id: Optional[str]) -> None:
    """Explicitly set the request_id for the current async context."""
    _REQUEST_ID.set(request_id or "")


def set_user_id(user_id: Optional[str]) -> None:
    """Explicitly set the user_id for the current async context."""
    _USER_ID.set(user_id or "")


def set_tenant_id(tenant_id: Optional[str]) -> None:
    """Explicitly set the tenant/org id for the current async context."""
    _TENANT_ID.set(tenant_id or "")


def clear_trace_id() -> None:
    """Reset trace_id (useful in tests)."""
    _TRACE_ID.set("")
    _REQUEST_ID.set("")
    _USER_ID.set("")
    _TENANT_ID.set("")
    _TRACE_CONTEXT.set(None)


def extract_from_headers(headers: Mapping[str, str]) -> str:
    """Extract or generate a trace id from incoming request headers."""
    trace_id = (
        headers.get(TRACE_HEADER)
        or headers.get(TRACE_HEADER.lower())
        or _extract_from_traceparent(headers.get(W3C_TRACEPARENT, ""))
        or _new_trace_id()
    )
    trace_id = "".join(c for c in trace_id if c.isalnum() or c in "-_")[:128]
    return trace_id or _new_trace_id()


@dataclass
class TraceContext:
    """Async context manager compatible with legacy tracing call sites."""

    trace_id: Optional[str] = None
    request_id: Optional[str] = None
    user_id: Optional[str] = None
    tenant_id: Optional[str] = None
    _events: list[dict[str, Any]] = field(default_factory=list)
    _trace_token: Optional[Token[str]] = field(default=None, init=False)
    _request_token: Optional[Token[str]] = field(default=None, init=False)
    _user_token: Optional[Token[str]] = field(default=None, init=False)
    _tenant_token: Optional[Token[str]] = field(default=None, init=False)
    _context_token: Optional[Token[Optional["TraceContext"]]] = field(default=None, init=False)

    def __enter__(self) -> "TraceContext":
        tid = self.trace_id or get_trace_id()
        self.trace_id = tid
        self._trace_token = _TRACE_ID.set(tid)
        self._request_token = _REQUEST_ID.set(self.request_id or "")
        self._user_token = _USER_ID.set(self.user_id or "")
        self._tenant_token = _TENANT_ID.set(self.tenant_id or "")
        self._context_token = _TRACE_CONTEXT.set(self)
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._context_token is not None:
            _TRACE_CONTEXT.reset(self._context_token)
        if self._tenant_token is not None:
            _TENANT_ID.reset(self._tenant_token)
        if self._user_token is not None:
            _USER_ID.reset(self._user_token)
        if self._request_token is not None:
            _REQUEST_ID.reset(self._request_token)
        if self._trace_token is not None:
            _TRACE_ID.reset(self._trace_token)

    async def __aenter__(self) -> "TraceContext":
        return self.__enter__()

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.__exit__(exc_type, exc, tb)

    def emit_event(self, **event: Any) -> None:
        event.setdefault("trace_id", self.trace_id or get_trace_id())
        self._events.append(event)

    def get_events(self) -> list[dict[str, Any]]:
        return list(self._events)


def get_trace_context() -> Optional[TraceContext]:
    """Return the active rich trace context, if one exists."""
    return _TRACE_CONTEXT.get()


def capture_trace_context() -> dict[str, str]:
    """Serialize current trace context for queue payloads or background jobs."""
    return {
        "trace_id": get_trace_id(),
        "request_id": _REQUEST_ID.get(""),
        "user_id": _USER_ID.get(""),
        "tenant_id": _TENANT_ID.get(""),
    }


def serialize_trace_context() -> dict[str, str]:
    """Alias for capture_trace_context, named for payload serialization."""
    return capture_trace_context()


def restore_trace_context(payload: Optional[Mapping[str, Any]]) -> TraceContext:
    """Build a sync/async context manager from a serialized trace payload."""
    payload = payload or {}
    values = {
        field_name: _clean_context_value(payload.get(field_name))
        for field_name in TRACE_CONTEXT_FIELDS
    }
    return TraceContext(**values)


def configure_trace_logging() -> None:
    """Install a trace-safe log record factory once for app startup."""
    if getattr(configure_trace_logging, "_configured", False):
        return
    old_factory = logging.getLogRecordFactory()

    def record_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = old_factory(*args, **kwargs)
        record.trace_id = _TRACE_ID.get("") or "-"
        record.request_id = _REQUEST_ID.get("") or "-"
        record.user_id = _USER_ID.get("") or "-"
        record.tenant_id = _TENANT_ID.get("") or "-"
        return record

    logging.setLogRecordFactory(record_factory)
    setattr(configure_trace_logging, "_configured", True)




def _new_trace_id() -> str:
    return uuid.uuid4().hex  # 32-char compact UUID


def _extract_from_traceparent(header: str) -> Optional[str]:
    """
    W3C traceparent format: {version}-{trace-id}-{parent-id}-{flags}
    We extract the 32-char trace-id segment.
    """
    parts = header.split("-")
    if len(parts) >= 2 and len(parts[1]) == 32:
        return parts[1]
    return None


def _clean_context_value(value: Any) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    return cleaned[:256]


# ── Logger adapter ─────────────────────────────────────────────

class _TraceLoggerAdapter(logging.LoggerAdapter):
    """Injects trace_id into every log record."""

    def process(self, msg: str, kwargs: Any) -> tuple[str, Any]:
        tid = get_trace_id()
        rid = _REQUEST_ID.get("")
        req_str = f" req={rid}" if rid else ""
        return f"[trace={tid}{req_str}] {msg}", kwargs


def bind_trace_logger(base_logger: logging.Logger) -> _TraceLoggerAdapter:
    """
    Return a LoggerAdapter that prepends [trace=<id>] to every message.

    Example:
        logger = bind_trace_logger(logging.getLogger(__name__))
        logger.info("LLM call started")
        # -> "INFO [trace=abc123...] LLM call started"
    """
    return _TraceLoggerAdapter(base_logger, {})


# ── Response injection ─────────────────────────────────────────

def inject_trace_response(response: Response, trace_id: Optional[str] = None) -> None:
    """
    Add the X-Trace-Id header to a FastAPI/Starlette Response.
    Call this near the end of any route handler.
    """
    tid = trace_id or get_trace_id()
    if tid:
        response.headers[TRACE_HEADER] = tid


def trace_headers(trace_id: Optional[str] = None) -> dict[str, str]:
    """
    Return a dict with trace headers suitable for passing to downstream
    HTTP clients or background job payloads.
    """
    tid = trace_id or get_trace_id()
    return {TRACE_HEADER: tid} if tid else {}


# ── FastAPI Middleware ─────────────────────────────────────────

class TraceContextMiddleware(BaseHTTPMiddleware):
    """
    Seeds the trace_id ContextVar for every incoming request.

    Priority:
      1. X-Trace-Id header (exact value, max 128 chars)
      2. traceparent header (W3C -- extracts trace-id segment)
      3. New UUID v4 (generated for this request)

    Adds X-Trace-Id to every response so clients can correlate logs.
    Also sets `request.state.trace_id` for route handlers.
    """

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Extract from headers
        trace_id = extract_from_headers(request.headers)

        set_trace_id(trace_id)
        request.state.trace_id = trace_id

        response = await call_next(request)
        response.headers[TRACE_HEADER] = trace_id
        return response


# ── Utility: decorate a coroutine to run with a copied trace_id ─

def with_trace(trace_id: str):
    """
    Decorator factory: run a coroutine with an explicit trace_id.
    Use when spawning asyncio.create_task() to preserve trace context.

    Example:
        task = asyncio.create_task(with_trace(get_trace_id())(my_coro()))
    """
    def decorator(coro):
        context = capture_trace_context()
        context["trace_id"] = trace_id

        async def _wrapper():
            async with restore_trace_context(context):
                return await coro

        return _wrapper()

    return decorator


def copy_trace_context() -> Callable:
    """
    Capture current trace context and return a callable that restores it.
    Useful for passing context into ThreadPoolExecutor or Celery tasks.

    Example:
        restore = copy_trace_context()
        loop.run_in_executor(None, lambda: (restore(), cpu_bound_fn()))
    """
    context = capture_trace_context()

    def restore() -> None:
        restored = restore_trace_context(context)
        restored.__enter__()

    return restore
