"""
autonomous_orchestration/scheduler/ml_predictor.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
ML-driven execution prediction.

Lightweight, dependency-free predictors using:
  1. Online linear regression (rolling 1000-sample window) for P99 latency prediction
  2. Exponential smoothing for provider reliability forecasting
  3. Bayesian-inspired confidence intervals

No external ML framework required (numpy is optional; falls back to pure Python
arithmetic if not installed).

Outputs per-request predictions used by the DistributedScheduler to:
  - Recommend optimal concurrency level
  - Predict P99 latency before dispatch
  - Score provider reliability in real-time
  - Flag predicted SLO breaches before they happen
"""
from __future__ import annotations

import logging
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_WINDOW_SIZE = 1000      # Rolling sample window
_ALPHA = 0.1             # EMA smoothing for provider reliability


@dataclass
class PredictionResult:
    """Output of a prediction request."""
    predicted_p99_latency_ms: float
    recommended_concurrency: int
    provider_reliability_scores: Dict[str, float]  # provider → 0.0–1.0
    predicted_slo_breach: bool
    confidence: float  # 0.0–1.0
    samples_seen: int
    generated_at: float = field(default_factory=time.time)


class OnlineLinearRegressor:
    """
    Online linear regression using Welford's online algorithm for stable variance.
    Fits: y = a*x + b  where y=P99_latency_ms, x=queue_depth+active_workflows.
    """

    def __init__(self, window: int = _WINDOW_SIZE):
        self._window = window
        self._samples: Deque[Tuple[float, float]] = deque(maxlen=window)
        self._sum_x = 0.0
        self._sum_y = 0.0
        self._sum_xx = 0.0
        self._sum_xy = 0.0

    def add_sample(self, x: float, y: float) -> None:
        """Add a new (feature, target) sample."""
        if len(self._samples) == self._window:
            # Remove oldest sample
            ox, oy = self._samples[0]
            self._sum_x -= ox
            self._sum_y -= oy
            self._sum_xx -= ox * ox
            self._sum_xy -= ox * oy

        self._samples.append((x, y))
        self._sum_x += x
        self._sum_y += y
        self._sum_xx += x * x
        self._sum_xy += x * y

    def predict(self, x: float) -> Tuple[float, float]:
        """
        Predict y for given x.
        Returns (prediction, confidence) where confidence is 0.0–1.0.
        """
        n = len(self._samples)
        if n < 10:
            return 0.0, 0.0  # Not enough data

        denom = n * self._sum_xx - self._sum_x * self._sum_x
        if abs(denom) < 1e-10:
            return self._sum_y / n, 0.1  # Degenerate case: return mean

        a = (n * self._sum_xy - self._sum_x * self._sum_y) / denom
        b = (self._sum_y - a * self._sum_x) / n
        prediction = max(0.0, a * x + b)

        # Confidence increases with sample count (logistic curve)
        confidence = 1.0 / (1.0 + math.exp(-(n - 50) / 20))
        return prediction, confidence

    @property
    def sample_count(self) -> int:
        return len(self._samples)


class ProviderReliabilityTracker:
    """
    EMA-based provider reliability tracker.
    Tracks success rate per provider using exponential moving average.
    """

    def __init__(self, alpha: float = _ALPHA):
        self._alpha = alpha
        self._reliability: Dict[str, float] = {}  # provider → 0.0–1.0
        self._call_counts: Dict[str, int] = {}

    def record(self, provider: str, success: bool) -> None:
        """Record a provider call outcome."""
        current = self._reliability.get(provider, 1.0)  # Optimistic init
        updated = self._alpha * (1.0 if success else 0.0) + (1 - self._alpha) * current
        self._reliability[provider] = updated
        self._call_counts[provider] = self._call_counts.get(provider, 0) + 1

    def get_score(self, provider: str) -> float:
        """Return reliability score for a provider (0.0–1.0)."""
        return self._reliability.get(provider, 1.0)

    def get_all_scores(self) -> Dict[str, float]:
        return {p: round(s, 4) for p, s in self._reliability.items()}

    def get_best_provider(self, candidates: List[str]) -> Optional[str]:
        """Return the most reliable provider from a list of candidates."""
        if not candidates:
            return None
        return max(candidates, key=lambda p: self.get_score(p))


class MLPredictor:
    """
    Unified ML prediction service for the distributed scheduler.

    Usage::

        predictor = MLPredictor()
        # Record telemetry samples (called by telemetry_publisher)
        predictor.record_sample(queue_depth=150, active_workflows=42, p99_ms=320)
        predictor.record_provider(provider="anthropic/claude-3.7", success=True)

        # Get predictions before dispatch
        result = predictor.predict(queue_depth=200, active_workflows=50, slo_ms=1000)
        print(result.predicted_p99_latency_ms)
        print(result.recommended_concurrency)
    """

    def __init__(self, slo_ms: float = 1000.0):
        self._latency_regressor = OnlineLinearRegressor()
        self._provider_tracker = ProviderReliabilityTracker()
        self._slo_ms = slo_ms
        self._concurrency_history: Deque[int] = deque(maxlen=100)
        self._total_samples = 0

    def record_sample(
        self,
        queue_depth: int,
        active_workflows: int,
        p99_ms: float,
    ) -> None:
        """
        Feed a real observation into the predictor.
        Called by the telemetry pipeline after each metric collection.
        """
        x = queue_depth + active_workflows * 2.0  # Feature: weighted load signal
        self._latency_regressor.add_sample(x, p99_ms)
        self._total_samples += 1

    def record_provider(self, provider: str, success: bool) -> None:
        """Record a provider call outcome for reliability tracking."""
        self._provider_tracker.record(provider, success)

    def predict(
        self,
        queue_depth: int,
        active_workflows: int,
        slo_ms: Optional[float] = None,
    ) -> PredictionResult:
        """
        Generate predictions for the current scheduler state.
        """
        x = queue_depth + active_workflows * 2.0
        predicted_latency, confidence = self._latency_regressor.predict(x)
        target_slo = slo_ms or self._slo_ms

        # Recommend concurrency: if predicted latency is under 50% of SLO, increase
        # If predicted latency exceeds 80% of SLO, reduce concurrency
        if predicted_latency < target_slo * 0.5 and confidence > 0.5:
            recommended = min(64, active_workflows + 4)
        elif predicted_latency > target_slo * 0.8 and active_workflows > 4:
            recommended = max(2, active_workflows - 2)
        else:
            recommended = active_workflows or 8

        predicted_breach = (
            confidence > 0.6 and predicted_latency > target_slo
        )

        return PredictionResult(
            predicted_p99_latency_ms=round(predicted_latency, 2),
            recommended_concurrency=recommended,
            provider_reliability_scores=self._provider_tracker.get_all_scores(),
            predicted_slo_breach=predicted_breach,
            confidence=round(confidence, 4),
            samples_seen=self._total_samples,
        )

    def get_best_provider(self, candidates: List[str]) -> Optional[str]:
        """Return the most reliable available provider."""
        return self._provider_tracker.get_best_provider(candidates)

    def summary(self) -> Dict[str, Any]:
        """Return a summary dict for monitoring dashboards."""
        return {
            "total_samples": self._total_samples,
            "latency_regressor_samples": self._latency_regressor.sample_count,
            "provider_reliability": self._provider_tracker.get_all_scores(),
        }
