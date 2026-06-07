"""
Circuit Breaker Implementation
Implements the Circuit Breaker pattern with three states:
  CLOSED   → normal operation
  OPEN     → failing fast (provider blocked)
  HALF-OPEN → testing recovery with probe requests
"""
from __future__ import annotations
import time
import threading
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional, Any
from collections import deque

logger = logging.getLogger(__name__)


class CircuitState(Enum):
    CLOSED = "closed"          # Normal operation
    OPEN = "open"              # Failing fast
    HALF_OPEN = "half_open"    # Testing recovery


@dataclass
class CircuitBreakerConfig:
    """Tunable parameters for the circuit breaker"""
    # CLOSED → OPEN transition
    failure_threshold: int = 5          # failures before tripping
    failure_rate_threshold: float = 0.5 # or 50% failure rate
    window_size: int = 20               # rolling window for failure rate

    # OPEN → HALF-OPEN transition
    open_duration_s: float = 30.0       # seconds to stay open

    # HALF-OPEN evaluation
    probe_count: int = 3                # successes needed to close
    probe_failure_limit: int = 1        # failures to re-open

    # Exponential backoff for open duration
    backoff_multiplier: float = 1.5
    max_open_duration_s: float = 300.0  # 5 minutes max


class CircuitBreakerOpenError(Exception):
    """Raised when a call is attempted on an open circuit"""
    def __init__(self, provider_id: str, retry_after_s: float):
        self.provider_id = provider_id
        self.retry_after_s = retry_after_s
        super().__init__(
            f"Circuit OPEN for provider '{provider_id}'. "
            f"Retry after {retry_after_s:.1f}s"
        )


class CircuitBreaker:
    """
    Thread-safe circuit breaker with sliding window failure detection
    and exponential backoff on repeated trips.
    """

    def __init__(self, provider_id: str, config: CircuitBreakerConfig = None):
        self.provider_id = provider_id
        self.config = config or CircuitBreakerConfig()

        self._state = CircuitState.CLOSED
        self._lock = threading.RLock()

        # Sliding window: True = success, False = failure
        self._window: deque[bool] = deque(maxlen=self.config.window_size)

        # Failure counters
        self._consecutive_failures = 0
        self._half_open_probes_succeeded = 0
        self._half_open_probes_failed = 0

        # Timing
        self._opened_at: Optional[float] = None
        self._current_open_duration_s: float = self.config.open_duration_s
        self._trip_count: int = 0

        # Telemetry
        self.total_calls: int = 0
        self.total_blocked: int = 0
        self.total_trips: int = 0

    @property
    def state(self) -> CircuitState:
        with self._lock:
            return self._get_state()

    @property
    def state_name(self) -> str:
        return self.state.value

    def _get_state(self) -> CircuitState:
        """State with automatic OPEN → HALF-OPEN transition"""
        if self._state == CircuitState.OPEN:
            elapsed = time.time() - (self._opened_at or 0)
            if elapsed >= self._current_open_duration_s:
                self._transition_to_half_open()
        return self._state

    def _transition_to_open(self):
        self._state = CircuitState.OPEN
        self._opened_at = time.time()
        self._trip_count += 1
        self.total_trips += 1
        # Exponential backoff
        self._current_open_duration_s = min(
            self.config.open_duration_s * (self.config.backoff_multiplier ** (self._trip_count - 1)),
            self.config.max_open_duration_s,
        )
        logger.warning(
            "Circuit OPENED for provider '%s'. Trip #%d, will retry in %.1fs",
            self.provider_id, self._trip_count, self._current_open_duration_s,
        )

    def _transition_to_half_open(self):
        self._state = CircuitState.HALF_OPEN
        self._half_open_probes_succeeded = 0
        self._half_open_probes_failed = 0
        logger.info("Circuit HALF-OPEN for provider '%s'", self.provider_id)

    def _transition_to_closed(self):
        self._state = CircuitState.CLOSED
        self._consecutive_failures = 0
        self._trip_count = 0  # reset backoff on successful recovery
        self._current_open_duration_s = self.config.open_duration_s
        logger.info("Circuit CLOSED for provider '%s' – recovery successful", self.provider_id)

    def allow_request(self) -> bool:
        """Returns True if the request should be allowed through"""
        with self._lock:
            self.total_calls += 1
            state = self._get_state()

            if state == CircuitState.CLOSED:
                return True

            if state == CircuitState.OPEN:
                self.total_blocked += 1
                return False

            if state == CircuitState.HALF_OPEN:
                # Only allow probe_count probes concurrently
                in_flight = (
                    self._half_open_probes_succeeded
                    + self._half_open_probes_failed
                )
                if in_flight < self.config.probe_count:
                    return True
                self.total_blocked += 1
                return False

        return True  # default allow

    def record_success(self):
        with self._lock:
            self._window.append(True)
            self._consecutive_failures = 0

            if self._state == CircuitState.HALF_OPEN:
                self._half_open_probes_succeeded += 1
                if self._half_open_probes_succeeded >= self.config.probe_count:
                    self._transition_to_closed()

    def record_failure(self, error: str = ""):
        with self._lock:
            self._window.append(False)
            self._consecutive_failures += 1

            if self._state == CircuitState.HALF_OPEN:
                self._half_open_probes_failed += 1
                if self._half_open_probes_failed >= self.config.probe_failure_limit:
                    self._transition_to_open()
                return

            if self._state == CircuitState.CLOSED:
                should_trip = (
                    self._consecutive_failures >= self.config.failure_threshold
                    or self._failure_rate() >= self.config.failure_rate_threshold
                )
                if should_trip:
                    self._transition_to_open()

    def _failure_rate(self) -> float:
        if not self._window:
            return 0.0
        failures = sum(1 for x in self._window if not x)
        return failures / len(self._window)

    def get_retry_after(self) -> float:
        """Seconds until OPEN circuit will transition to HALF_OPEN"""
        with self._lock:
            if self._state != CircuitState.OPEN:
                return 0.0
            elapsed = time.time() - (self._opened_at or 0)
            return max(0.0, self._current_open_duration_s - elapsed)

    def force_open(self):
        with self._lock:
            self._transition_to_open()

    def force_close(self):
        with self._lock:
            self._transition_to_closed()

    def status_dict(self) -> dict:
        with self._lock:
            return {
                "provider_id": self.provider_id,
                "state": self._get_state().value,
                "failure_rate": round(self._failure_rate(), 4),
                "consecutive_failures": self._consecutive_failures,
                "trip_count": self._trip_count,
                "retry_after_s": self.get_retry_after(),
                "total_calls": self.total_calls,
                "total_blocked": self.total_blocked,
                "total_trips": self.total_trips,
                "window_size": len(self._window),
            }


class CircuitBreakerRegistry:
    """Global registry of circuit breakers, one per provider"""

    _instance: Optional["CircuitBreakerRegistry"] = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._breakers: dict[str, CircuitBreaker] = {}
                cls._instance._registry_lock = threading.Lock()
        return cls._instance

    def get(self, provider_id: str, config: CircuitBreakerConfig = None) -> CircuitBreaker:
        with self._registry_lock:
            if provider_id not in self._breakers:
                self._breakers[provider_id] = CircuitBreaker(provider_id, config)
            return self._breakers[provider_id]

    def all_statuses(self) -> list[dict]:
        with self._registry_lock:
            return [b.status_dict() for b in self._breakers.values()]

    def healthy_providers(self) -> list[str]:
        """Provider IDs where circuit is CLOSED or HALF_OPEN"""
        with self._registry_lock:
            return [
                pid for pid, cb in self._breakers.items()
                if cb.state != CircuitState.OPEN
            ]

    def reset_all(self):
        with self._registry_lock:
            for cb in self._breakers.values():
                cb.force_close()


# Global registry singleton
circuit_registry = CircuitBreakerRegistry()
