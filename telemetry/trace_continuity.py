"""
telemetry/trace_continuity.py
──────────────────────────────
W3C TraceContext traceparent continuity and tail-based trace sampling engine.

Implements unified context propagation across:
1. REST endpoints (HTTP headers)
2. WebSocket frames (Message payloads/headers)
3. Redis Streams & PubSub messages
4. Background tasks and workers

Includes a tail-based sampling rule matching critical latency SLO bounds and
zero-leakage error flags to enforce cost-effective planetary-scale telemetry.
"""
from __future__ import annotations

import logging
import random
import time
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

try:
    from opentelemetry import trace, context
    from opentelemetry.trace import SpanContext, TraceFlags
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
    _OTEL_AVAILABLE = True
except ImportError:
    _OTEL_AVAILABLE = False

# ---------------------------------------------------------------------------
# W3C traceparent standard parser / builder
# ---------------------------------------------------------------------------
def parse_w3c_traceparent(traceparent: str) -> Optional[Tuple[str, str, str]]:
    """
    Parses a W3C traceparent header.
    Format: version-trace_id-parent_id-trace_flags
    Example: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01
    """
    if not traceparent:
        return None
    
    parts = traceparent.split("-")
    if len(parts) < 4:
        return None
    
    version, trace_id, parent_id, flags = parts[0], parts[1], parts[2], parts[3]
    if len(trace_id) != 32 or len(parent_id) != 16:
        return None
        
    return trace_id, parent_id, flags


def make_w3c_traceparent(trace_id: str, parent_id: str, flags: str = "01") -> str:
    """
    Constructs a valid W3C traceparent header.
    """
    return f"00-{trace_id}-{parent_id}-{flags}"


# ---------------------------------------------------------------------------
# Cross-Boundary Context Propagation Handlers
# ---------------------------------------------------------------------------

class TraceContextPropagator:
    """
    Unified propagation engine for injecting/extracting trace context across
    REST (HTTP), WebSockets, and Redis Streams/PubSub.
    """
    
    @staticmethod
    def inject_to_headers(headers: Dict[str, str]) -> Dict[str, str]:
        """Inject current trace context into an HTTP headers dictionary."""
        if not _OTEL_AVAILABLE:
            return headers
        try:
            TraceContextTextMapPropagator().inject(headers)
        except Exception as e:
            logger.debug("Failed to inject trace context to headers: %s", e)
        return headers

    @staticmethod
    def extract_from_headers(headers: Dict[str, str]) -> Any:
        """Extract trace context from an incoming HTTP headers dictionary."""
        if not _OTEL_AVAILABLE:
            return None
        try:
            return TraceContextTextMapPropagator().extract(headers)
        except Exception as e:
            logger.debug("Failed to extract trace context from headers: %s", e)
            return None

    @staticmethod
    def inject_to_dict(carrier: Dict[str, Any]) -> Dict[str, Any]:
        """Inject current trace context directly into an arbitrary dictionary payload."""
        if not _OTEL_AVAILABLE:
            return carrier
        try:
            headers: Dict[str, str] = {}
            TraceContextTextMapPropagator().inject(headers)
            if "traceparent" in headers:
                carrier["traceparent"] = headers["traceparent"]
        except Exception as e:
            logger.debug("Failed to inject trace context to dict: %s", e)
        return carrier

    @staticmethod
    def extract_from_dict(carrier: Dict[str, Any]) -> Any:
        """Extract trace context from a dictionary payload (e.g. WebSocket frame or Redis message)."""
        if not _OTEL_AVAILABLE:
            return None
        try:
            traceparent = carrier.get("traceparent")
            if traceparent:
                headers = {"traceparent": str(traceparent)}
                return TraceContextTextMapPropagator().extract(headers)
        except Exception as e:
            logger.debug("Failed to extract trace context from dict: %s", e)
        return None


# ---------------------------------------------------------------------------
# Tail-Based Trace Sampling Engine (Telemetry Cost Controls)
# ---------------------------------------------------------------------------

class TailSamplerDecision:
    """
    Decision wrapper for tail-based trace sampling.
    Enforces W3C-compliant trace flags and allows local trace dropping.
    """
    def __init__(self, sample_ratio: float = 0.01, slo_latency_ms: float = 1000.0):
        self.sample_ratio = sample_ratio  # Drop 99% of positive status logs (keep 1%)
        self.slo_latency_ms = slo_latency_ms

    def should_retain(self, status_code: int, latency_ms: float, has_error: bool, tenant_id: str) -> bool:
        """
        Calculates tail sampling logic at span completion to reduce telemetry bills.
        
        Rules:
        - KEEP 100% of errors or failures.
        - KEEP 100% of requests breaching SLO latency thresholds.
        - Probabilistically sample 1% (sample_ratio = 0.01) of healthy/fast requests.
        """
        # Always retain errors
        if has_error or (status_code >= 400):
            return True
            
        # Always retain SLO breaches
        if latency_ms >= self.slo_latency_ms:
            return True
            
        # Probabilistically sample healthy requests
        return random.random() < self.sample_ratio

    def get_sampled_flags(self, should_sample: bool) -> str:
        """Returns the trace flags hex code according to W3C TraceContext (01 or 00)."""
        return "01" if should_sample else "00"


# Global instances for reuse
propagator = TraceContextPropagator()
tail_sampler = TailSamplerDecision(sample_ratio=0.05, slo_latency_ms=500.0)
