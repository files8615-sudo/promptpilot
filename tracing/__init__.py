"""
tracing/__init__.py
"""
from tracing.propagation import (  # noqa: F401
    inject_headers,
    extract_context,
    format_traceparent,
    current_trace_id,
    current_span_id,
    log_with_trace,
    attach_context,
    detach_context,
    correlation_id_or_new,
)
