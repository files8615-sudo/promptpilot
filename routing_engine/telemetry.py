"""
Routing Telemetry & Observability
Collects, aggregates, and exposes routing metrics via:
  - In-memory time-series counters
  - Structured event log (routing decisions, fallbacks, errors)
  - Provider-level latency histograms
  - OpenTelemetry-compatible span attributes
"""
from __future__ import annotations
import time
import uuid
import threading
import logging
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any
from enum import Enum

logger = logging.getLogger(__name__)


class RoutingOutcome(Enum):
    SUCCESS = "success"
    CACHE_HIT = "cache_hit"
    FALLBACK = "fallback"              # routed to secondary after primary failed
    CIRCUIT_OPEN = "circuit_open"      # blocked by circuit breaker
    BUDGET_EXCEEDED = "budget_exceeded"
    NO_ELIGIBLE_PROVIDER = "no_eligible_provider"
    TIMEOUT = "timeout"
    ERROR = "error"


@dataclass
class RoutingEvent:
    """Immutable record of a single routing decision"""
    request_id: str
    ts: float
    user_id: str
    org_id: str
    selected_provider: Optional[str]
    candidate_providers: List[str]
    routing_strategy: str
    outcome: RoutingOutcome
    latency_ms: float
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cache_hit: bool = False
    fallback_chain: List[str] = field(default_factory=list)
    error_message: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "request_id": self.request_id,
            "ts": self.ts,
            "user_id": self.user_id,
            "org_id": self.org_id,
            "selected_provider": self.selected_provider,
            "candidate_providers": self.candidate_providers,
            "routing_strategy": self.routing_strategy,
            "outcome": self.outcome.value,
            "latency_ms": round(self.latency_ms, 2),
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "cache_hit": self.cache_hit,
            "fallback_chain": self.fallback_chain,
            "error_message": self.error_message,
            "metadata": self.metadata,
        }


class LatencyHistogram:
    """Approximate histogram using fixed buckets (ms)"""

    BUCKETS = [50, 100, 200, 300, 500, 750, 1000, 1500, 2000, 3000, 5000, 10000]

    def __init__(self):
        self._counts = defaultdict(int)   # bucket_upper_ms → count
        self._sum = 0.0
        self._count = 0
        self._lock = threading.Lock()

    def record(self, latency_ms: float):
        with self._lock:
            self._sum += latency_ms
            self._count += 1
            for bucket in self.BUCKETS:
                if latency_ms <= bucket:
                    self._counts[bucket] += 1
                    break
            else:
                self._counts["inf"] += 1

    def percentile(self, p: float) -> float:
        """Approximate percentile (0-100)"""
        with self._lock:
            if not self._count:
                return 0.0
            target = self._count * (p / 100)
            cumulative = 0
            for bucket in self.BUCKETS:
                cumulative += self._counts.get(bucket, 0)
                if cumulative >= target:
                    return float(bucket)
            return float(self.BUCKETS[-1])

    def mean(self) -> float:
        with self._lock:
            return self._sum / self._count if self._count else 0.0

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "count": self._count,
                "mean_ms": round(self.mean(), 2),
                "p50_ms": self.percentile(50),
                "p90_ms": self.percentile(90),
                "p99_ms": self.percentile(99),
                "buckets": dict(self._counts),
            }


class ProviderMetrics:
    """Per-provider rolling metrics"""

    def __init__(self, provider_id: str):
        self.provider_id = provider_id
        self.total_requests = 0
        self.successful_requests = 0
        self.failed_requests = 0
        self.cache_hits = 0
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.total_cost_usd = 0.0
        self.latency_histogram = LatencyHistogram()
        self._lock = threading.Lock()

        # Rolling 5-minute window for RPM calculation
        self._request_timestamps: deque = deque()

    def record(self, success: bool, latency_ms: float, input_tokens: int,
               output_tokens: int, cost_usd: float, cache_hit: bool = False):
        with self._lock:
            self.total_requests += 1
            if success:
                self.successful_requests += 1
            else:
                self.failed_requests += 1
            if cache_hit:
                self.cache_hits += 1
            self.total_input_tokens += input_tokens
            self.total_output_tokens += output_tokens
            self.total_cost_usd += cost_usd
            self.latency_histogram.record(latency_ms)

            now = time.time()
            self._request_timestamps.append(now)
            # Keep only last 60 seconds
            while self._request_timestamps and now - self._request_timestamps[0] > 60:
                self._request_timestamps.popleft()

    @property
    def success_rate(self) -> float:
        if not self.total_requests:
            return 1.0
        return self.successful_requests / self.total_requests

    @property
    def error_rate(self) -> float:
        return 1.0 - self.success_rate

    @property
    def rpm(self) -> float:
        """Requests per minute over last 60s"""
        return len(self._request_timestamps)

    def snapshot(self) -> dict:
        return {
            "provider_id": self.provider_id,
            "total_requests": self.total_requests,
            "successful_requests": self.successful_requests,
            "failed_requests": self.failed_requests,
            "cache_hits": self.cache_hits,
            "success_rate": round(self.success_rate, 4),
            "error_rate": round(self.error_rate, 4),
            "rpm": self.rpm,
            "total_input_tokens": self.total_input_tokens,
            "total_output_tokens": self.total_output_tokens,
            "total_cost_usd": round(self.total_cost_usd, 6),
            "latency": self.latency_histogram.snapshot(),
        }


class RoutingTelemetry:
    """
    Central telemetry collector for routing decisions.
    Thread-safe singleton.
    """

    _instance: Optional["RoutingTelemetry"] = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                obj = super().__new__(cls)
                obj._events: deque = deque(maxlen=10000)   # circular buffer
                obj._provider_metrics: Dict[str, ProviderMetrics] = defaultdict(
                    lambda: ProviderMetrics("unknown")
                )
                obj._global_latency = LatencyHistogram()
                obj._lock2 = threading.Lock()

                # Global counters
                obj.total_requests = 0
                obj.total_cache_hits = 0
                obj.total_fallbacks = 0
                obj.total_errors = 0
                obj.total_cost_usd = 0.0
                obj.total_tokens = 0
                obj._start_ts = time.time()

                cls._instance = obj
        return cls._instance

    def _provider_metrics_for(self, provider_id: str) -> ProviderMetrics:
        with self._lock2:
            if provider_id not in self._provider_metrics:
                self._provider_metrics[provider_id] = ProviderMetrics(provider_id)
            return self._provider_metrics[provider_id]

    def record_event(self, event: RoutingEvent):
        with self._lock2:
            self._events.append(event)
            self.total_requests += 1
            self.total_cost_usd += event.cost_usd
            self.total_tokens += event.input_tokens + event.output_tokens

            if event.cache_hit:
                self.total_cache_hits += 1
            if event.fallback_chain:
                self.total_fallbacks += 1
            if event.outcome in (RoutingOutcome.ERROR, RoutingOutcome.TIMEOUT):
                self.total_errors += 1

            self._global_latency.record(event.latency_ms)

        if event.selected_provider:
            pm = self._provider_metrics_for(event.selected_provider)
            pm.record(
                success=event.outcome in (RoutingOutcome.SUCCESS, RoutingOutcome.CACHE_HIT, RoutingOutcome.FALLBACK),
                latency_ms=event.latency_ms,
                input_tokens=event.input_tokens,
                output_tokens=event.output_tokens,
                cost_usd=event.cost_usd,
                cache_hit=event.cache_hit,
            )

    def recent_events(self, n: int = 100) -> List[dict]:
        with self._lock2:
            return [e.to_dict() for e in list(self._events)[-n:]]

    def provider_stats(self) -> List[dict]:
        with self._lock2:
            return [pm.snapshot() for pm in self._provider_metrics.values()]

    def global_stats(self) -> dict:
        uptime = time.time() - self._start_ts
        with self._lock2:
            return {
                "uptime_s": round(uptime, 2),
                "total_requests": self.total_requests,
                "total_cache_hits": self.total_cache_hits,
                "cache_hit_rate": round(self.total_cache_hits / max(1, self.total_requests), 4),
                "total_fallbacks": self.total_fallbacks,
                "total_errors": self.total_errors,
                "error_rate": round(self.total_errors / max(1, self.total_requests), 4),
                "total_cost_usd": round(self.total_cost_usd, 6),
                "total_tokens": self.total_tokens,
                "throughput_rps": round(self.total_requests / max(1, uptime), 2),
                "global_latency": self._global_latency.snapshot(),
            }

    def export_jsonl(self, n: int = 1000) -> str:
        import json
        events = self.recent_events(n)
        return "\n".join(json.dumps(e) for e in events)


# Singleton
routing_telemetry = RoutingTelemetry()


def new_request_id() -> str:
    return str(uuid.uuid4())
