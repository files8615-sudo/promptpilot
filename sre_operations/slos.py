"""
sre_operations.slos
===================
Service Level Objectives (SLOs) and Service Level Indicators (SLIs).

Defines the core reliability metrics for the AI Prompt Intelligence platform.
Includes continuous SLO monitoring and Error Budget tracking (28-day rolling).
"""
from __future__ import annotations

import time
import threading
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Callable


# ─────────────────────────────────────────────
# Enums and Models
# ─────────────────────────────────────────────

class SLIType(str, Enum):
    AVAILABILITY   = "availability"       # % of requests not returning 5xx
    LATENCY        = "latency"            # % of requests completing within threshold
    SAFETY_BLOCKS  = "safety_blocks"      # % of requests blocked by safety (diagnostic)
    TOKEN_YIELD    = "token_yield"        # % of requests meeting minimum tokens/sec
    CACHE_HIT_RATE = "cache_hit_rate"     # % of requests served from cache


@dataclass
class SLO:
    id:               str
    name:             str
    sli_type:         SLIType
    target_percent:   float               # e.g., 99.9
    time_window_sec:  int                 # Rolling window (e.g., 28 days = 2419200)
    latency_threshold_ms: Optional[float] = None # For LATENCY SLIs
    yield_threshold_tps: Optional[float]  = None # For TOKEN_YIELD SLIs


@dataclass
class SLIEvent:
    """An atomic observation for an SLI."""
    sli_type:     SLIType
    is_success:   bool
    ts:           float = field(default_factory=time.time)
    metadata:     Dict[str, str] = field(default_factory=dict)


@dataclass
class ErrorBudgetStatus:
    slo_id:             str
    target_percent:     float
    current_percent:    float
    budget_total:       int
    budget_remaining:   int
    is_exhausted:       bool
    burn_rate_1h:       float   # Multiple of normal burn rate
    burn_rate_24h:      float


# ─────────────────────────────────────────────
# Default Fortune-100 SLOs
# ─────────────────────────────────────────────

ENTERPRISE_SLOS = [
    SLO("SLO-AVAIL", "API Availability 99.9%", SLIType.AVAILABILITY, 99.9, 28*24*3600),
    SLO("SLO-LAT-P95", "p95 Latency < 1000ms", SLIType.LATENCY, 95.0, 28*24*3600, latency_threshold_ms=1000),
    SLO("SLO-YIELD", "Streaming Yield > 50 t/s", SLIType.TOKEN_YIELD, 99.0, 7*24*3600, yield_threshold_tps=50.0),
    SLO("SLO-CACHE", "Cache Hit Rate > 20%", SLIType.CACHE_HIT_RATE, 20.0, 24*3600),
]


# ─────────────────────────────────────────────
# SLO / SLI Tracker
# ─────────────────────────────────────────────

class SLOTracker:
    """
    Maintains sliding windows of SLI events and calculates error budgets.
    Thread-safe implementation for high-throughput environments.
    Note: In production, this would read from a TSDB (Prometheus/Datadog).
          This implements an in-memory sliding window for operational capability.
    """

    def __init__(self, slos: List[SLO] = ENTERPRISE_SLOS):
        self.slos = {s.id: s for s in slos}
        self._lock = threading.RLock()
        
        # In-memory storage: sli_type -> deque of (ts, is_success)
        self._events: Dict[SLIType, deque[tuple[float, bool]]] = {
            stype: deque(maxlen=100_000) for stype in SLIType
        }

    def record_event(self, sli_type: SLIType, is_success: bool, metadata: Optional[Dict[str, str]] = None) -> None:
        """Record a single SLI observation."""
        with self._lock:
            self._events[sli_type].append((time.time(), is_success))

    def record_request(self, status_code: int, latency_ms: float, tokens_per_sec: float, cache_hit: bool) -> None:
        """Helper to record all standard SLIs from a single API request."""
        now = time.time()
        with self._lock:
            # Availability: 5xx are failures
            self._events[SLIType.AVAILABILITY].append((now, status_code < 500))
            
            # Latency: check against threshold of the LATENCY SLO
            for slo in self.slos.values():
                if slo.sli_type == SLIType.LATENCY and slo.latency_threshold_ms:
                    self._events[SLIType.LATENCY].append((now, latency_ms <= slo.latency_threshold_ms))
                if slo.sli_type == SLIType.TOKEN_YIELD and slo.yield_threshold_tps:
                    self._events[SLIType.TOKEN_YIELD].append((now, tokens_per_sec >= slo.yield_threshold_tps))
            
            # Cache
            self._events[SLIType.CACHE_HIT_RATE].append((now, cache_hit))

    def get_budget_status(self, slo_id: str) -> ErrorBudgetStatus:
        """Calculate the current error budget status for an SLO."""
        slo = self.slos.get(slo_id)
        if not slo:
            raise ValueError(f"Unknown SLO: {slo_id}")

        now = time.time()
        window_start = now - slo.time_window_sec

        with self._lock:
            # Filter events for this SLO's window
            events = [e for e in self._events[slo.sli_type] if e[0] >= window_start]
            
            total = len(events)
            if total == 0:
                # Default to perfect if no data
                return ErrorBudgetStatus(
                    slo_id=slo.id, target_percent=slo.target_percent, current_percent=100.0,
                    budget_total=0, budget_remaining=0, is_exhausted=False,
                    burn_rate_1h=0.0, burn_rate_24h=0.0
                )
            
            successes = sum(1 for e in events if e[1])
            current_percent = (successes / total) * 100.0
            
            # Budget calculation
            allowed_failures = int(total * (1.0 - (slo.target_percent / 100.0)))
            actual_failures = total - successes
            budget_remaining = allowed_failures - actual_failures
            
            # Burn rates
            start_1h = now - 3600
            start_24h = now - 86400
            
            ev_1h = [e for e in events if e[0] >= start_1h]
            ev_24h = [e for e in events if e[0] >= start_24h]
            
            # Baseline burn rate = (100 - target_percent)
            baseline_fail_rate = (100.0 - slo.target_percent) / 100.0
            
            def calc_burn(ev_list: list) -> float:
                if not ev_list or baseline_fail_rate == 0: return 0.0
                fails = sum(1 for e in ev_list if not e[1])
                fail_rate = fails / len(ev_list)
                return fail_rate / baseline_fail_rate
                
            burn_1h = calc_burn(ev_1h)
            burn_24h = calc_burn(ev_24h)

            return ErrorBudgetStatus(
                slo_id=slo.id,
                target_percent=slo.target_percent,
                current_percent=current_percent,
                budget_total=allowed_failures,
                budget_remaining=budget_remaining,
                is_exhausted=budget_remaining < 0,
                burn_rate_1h=burn_1h,
                burn_rate_24h=burn_24h
            )

    def evaluate_all(self) -> Dict[str, ErrorBudgetStatus]:
        """Evaluate all defined SLOs."""
        return {slo_id: self.get_budget_status(slo_id) for slo_id in self.slos.keys()}

    def prune(self) -> None:
        """Remove events outside of the maximum SLO window to save memory."""
        now = time.time()
        max_window = max(slo.time_window_sec for slo in self.slos.values())
        cutoff = now - max_window
        with self._lock:
            for stype, events in self._events.items():
                while events and events[0][0] < cutoff:
                    events.popleft()


# Module-level singleton
slo_tracker = SLOTracker()
