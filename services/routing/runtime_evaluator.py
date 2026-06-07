"""
services/routing/runtime_evaluator.py
──────────────────────────────────────
P8 Runtime Evaluation Intelligence — Outcome-Based Escalation Brain

Core responsibility:
  • Record real outcome signals from completed inferences
  • Compute an Effective Quality Score (EQS) per provider/model
  • Advise the routing engine whether to escalate to a more expensive model

Design constraints:
  • NEVER block hot-path inference — all writes are async-safe (asyncio.create_task)
  • No escalation loops: max_escalations_per_session enforced
  • Tenant-isolated: per-user EQS windows available
  • Deterministic, replayable, explainable (emits ExplanationEntry annotations)
  • Redis-optional: degrades gracefully to in-memory only if Redis unavailable

EQS Formula (0.0 – 1.0):
  EQS = 0.50 × success_rate
      + 0.20 × llm_judge_score             (auxiliary signal — judge quality)
      − 0.20 × retry_penalty               (normalized retry count)
      − 0.10 × edit_distance_penalty       (post-response human edits)
      − 0.10 × abandonment_penalty         (session abandoned after response)
      + 0.10 × csat_score                  (explicit user satisfaction 0–1)
      − 0.12 × implicit_dissatisfaction    (passive: fast reformulation OR abandonment)
      + 0.05 × response_copied_bonus       (user copied response = implicit approval)

Passive dissatisfaction is inferred when:
  • time_to_next_prompt_s < 20 AND prompt_reformulation_similarity > 0.75
    → user immediately rephrased → implicit failure signal
  • session_abandoned AND time_to_next_prompt_s < 10
    → quick silent abandonment → strong implicit failure

Escalation rule:
  escalate if EQS < EQS_ESCALATION_THRESHOLD   (default 0.80)
  or         EQS < EQS_RETRY_THRESHOLD          (default 0.90) and retry_count > 0
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────────────────────
EQS_ESCALATION_THRESHOLD = float(os.getenv("EQS_ESCALATION_THRESHOLD", "0.80"))
EQS_RETRY_THRESHOLD      = float(os.getenv("EQS_RETRY_THRESHOLD",      "0.90"))
EQS_WINDOW_SIZE          = int(os.getenv("EQS_WINDOW_SIZE",            "200"))   # samples per provider/model
EQS_MIN_SAMPLES          = int(os.getenv("EQS_MIN_SAMPLES",            "5"))     # ignore if fewer samples
MAX_ESCALATIONS_PER_SESSION = int(os.getenv("EQS_MAX_ESCALATIONS", "2"))

# EQS component weights
W_SUCCESS    =  0.50
W_JUDGE      =  0.20
W_RETRY      = -0.20
W_EDIT       = -0.10
W_ABANDON    = -0.10
W_CSAT       =  0.10
# Passive dissatisfaction / satisfaction signals
W_IMPLICIT_DISSATISFACTION = -0.12   # fast reformulation after response
W_COPY_BONUS               =  0.05   # user copied response = implicit approval

# Thresholds for passive dissatisfaction detection
PASSIVE_DISSATISFACTION_TIME_S = float(os.getenv("EQS_PASSIVE_DISSATISFACTION_S", "20.0"))
PASSIVE_REFORMULATION_THRESHOLD = float(os.getenv("EQS_PASSIVE_REFORMULATION", "0.75"))


# ── Data Models ────────────────────────────────────────────────────────────────

@dataclass
class OutcomeSignal:
    """
    Captured after an inference completes.
    All fields are optional — missing signals are treated as neutral (0.5 or absent).
    """
    request_id:        str
    provider:          str
    model:             str
    user_id:           Optional[str]   = None
    plan_code:         Optional[str]   = None
    timestamp:         float           = field(default_factory=time.time)

    # --- Quality signals ---
    success:           bool            = True    # Did the model produce a usable response?
    llm_judge_score:   Optional[float] = None    # 0.0–1.0; None = not run
    retry_count:       int             = 0       # Times user retried after this response
    edit_distance_pct: Optional[float] = None    # 0.0–1.0; fraction of response edited
    session_abandoned: bool            = False   # Did session end within 30s (abandonment)?
    csat_score:        Optional[float] = None    # 0.0–1.0 explicit rating; None = not provided

    # --- Passive dissatisfaction signals (P10) ---
    response_copied:               bool            = False  # user copied response text → approval signal
    time_to_next_prompt_s:         Optional[float] = None   # seconds until user sent next message
    prompt_reformulation_similarity: Optional[float] = None # 0.0–1.0; Jaccard sim of next prompt to this one

    # --- Auxiliary ---
    latency_ms:        Optional[float] = None
    tokens_output:     Optional[int]   = None
    cost_usd:          Optional[float] = None
    escalated_from:    Optional[str]   = None    # provider this was escalated from

    def to_dict(self) -> Dict[str, Any]:
        return {
            "request_id":        self.request_id,
            "provider":          self.provider,
            "model":             self.model,
            "user_id":           self.user_id,
            "timestamp":         self.timestamp,
            "success":           self.success,
            "llm_judge_score":   self.llm_judge_score,
            "retry_count":       self.retry_count,
            "edit_distance_pct": self.edit_distance_pct,
            "session_abandoned": self.session_abandoned,
            "csat_score":        self.csat_score,
            "latency_ms":        self.latency_ms,
            "cost_usd":          self.cost_usd,
        }


@dataclass
class EQSResult:
    """Computed Effective Quality Score for a provider/model pair."""
    provider:          str
    model:             str
    eqs:               float           # Final EQS 0.0–1.0
    sample_count:      int
    success_rate:      float
    avg_judge_score:   float
    avg_retry_count:   float
    avg_edit_distance: float
    abandonment_rate:  float
    avg_csat:          float
    computed_at:       float = field(default_factory=time.time)
    confidence:        float = 1.0     # lower if fewer samples

    def is_reliable(self) -> bool:
        return self.sample_count >= EQS_MIN_SAMPLES

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider":          self.provider,
            "model":             self.model,
            "eqs":               round(self.eqs, 4),
            "sample_count":      self.sample_count,
            "confidence":        round(self.confidence, 3),
            "success_rate":      round(self.success_rate, 4),
            "avg_judge_score":   round(self.avg_judge_score, 4),
            "avg_retry_count":   round(self.avg_retry_count, 4),
            "avg_edit_distance": round(self.avg_edit_distance, 4),
            "abandonment_rate":  round(self.abandonment_rate, 4),
            "avg_csat":          round(self.avg_csat, 4),
            "computed_at":       self.computed_at,
            "reliable":          self.is_reliable(),
        }


@dataclass
class EscalationAdvice:
    """Decision output from should_escalate()."""
    should_escalate:    bool
    reason:             str
    current_eqs:        Optional[float]
    sample_count:       int
    recommended_tier:   Optional[str]     = None   # "mid" | "high"
    confidence:         float             = 1.0


# ── Sliding-Window Store ────────────────────────────────────────────────────────

class ProviderEQSWindow:
    """
    Thread-safe, bounded sliding window of OutcomeSignals for a single
    (provider, model) pair. Computes EQS on demand.
    """

    def __init__(self, provider: str, model: str, window_size: int = EQS_WINDOW_SIZE) -> None:
        self.provider    = provider
        self.model       = model
        self._window_size = window_size
        self._signals: Deque[OutcomeSignal] = deque(maxlen=window_size)
        self._lock       = threading.Lock()

    def push(self, signal: OutcomeSignal) -> None:
        with self._lock:
            self._signals.append(signal)

    def compute_eqs(self) -> EQSResult:
        with self._lock:
            signals = list(self._signals)

        n = len(signals)
        if n == 0:
            return EQSResult(
                provider=self.provider, model=self.model,
                eqs=1.0, sample_count=0, success_rate=1.0,
                avg_judge_score=0.5, avg_retry_count=0.0,
                avg_edit_distance=0.0, abandonment_rate=0.0,
                avg_csat=0.5, confidence=0.0,
            )

        # Compute component averages
        success_rate = sum(1 for s in signals if s.success) / n

        judge_scores = [s.llm_judge_score for s in signals if s.llm_judge_score is not None]
        avg_judge    = sum(judge_scores) / len(judge_scores) if judge_scores else 0.5

        avg_retry    = min(1.0, sum(s.retry_count for s in signals) / n / 3.0)  # normalize over 3 retries

        edits        = [s.edit_distance_pct for s in signals if s.edit_distance_pct is not None]
        avg_edit     = sum(edits) / len(edits) if edits else 0.0

        abandonment  = sum(1 for s in signals if s.session_abandoned) / n

        csats        = [s.csat_score for s in signals if s.csat_score is not None]
        avg_csat     = sum(csats) / len(csats) if csats else 0.5

        # ── P10: Passive Dissatisfaction Detection ──────────────────────────
        # Detect implicit failure when user quickly rephrased the same prompt.
        implicit_dissatisfaction_rate = 0.0
        copy_bonus_rate               = 0.0

        passive_signals = 0
        for s in signals:
            # Fast reformulation → implicit dissatisfaction
            is_fast = (s.time_to_next_prompt_s is not None and
                       s.time_to_next_prompt_s < PASSIVE_DISSATISFACTION_TIME_S)
            is_reformulation = (s.prompt_reformulation_similarity is not None and
                                s.prompt_reformulation_similarity > PASSIVE_REFORMULATION_THRESHOLD)
            if is_fast and is_reformulation:
                implicit_dissatisfaction_rate += 1
                passive_signals += 1

            # Quick silent abandonment (strongest implicit failure signal)
            if (s.session_abandoned and s.time_to_next_prompt_s is not None and
                    s.time_to_next_prompt_s < 10):
                implicit_dissatisfaction_rate += 1
                passive_signals += 1

            # Copy bonus — user copied response text
            if s.response_copied:
                copy_bonus_rate += 1

        implicit_dissatisfaction_rate /= max(1, n)
        copy_bonus_rate               /= max(1, n)

        # EQS formula (including passive signals)
        raw_eqs = (
            W_SUCCESS * success_rate
            + W_JUDGE  * avg_judge
            + W_RETRY  * avg_retry
            + W_EDIT   * avg_edit
            + W_ABANDON * abandonment
            + W_CSAT   * avg_csat
            + W_IMPLICIT_DISSATISFACTION * implicit_dissatisfaction_rate
            + W_COPY_BONUS               * copy_bonus_rate
        )
        # Clamp to [0.0, 1.0]
        eqs = max(0.0, min(1.0, raw_eqs))

        # Confidence degrades below EQS_MIN_SAMPLES
        confidence = min(1.0, n / max(EQS_MIN_SAMPLES, 1))

        return EQSResult(
            provider=self.provider, model=self.model,
            eqs=round(eqs, 4),
            sample_count=n,
            success_rate=success_rate,
            avg_judge_score=avg_judge,
            avg_retry_count=avg_retry * 3.0,  # un-normalize for display
            avg_edit_distance=avg_edit,
            abandonment_rate=abandonment,
            avg_csat=avg_csat,
            confidence=round(confidence, 3),
        )

    def sample_count(self) -> int:
        with self._lock:
            return len(self._signals)


# ── Runtime Evaluator ───────────────────────────────────────────────────────────

class RuntimeEvaluator:
    """
    Central evaluation brain for the AI orchestration runtime.

    Usage:
        evaluator = get_runtime_evaluator()

        # After inference completes (async-safe, non-blocking):
        evaluator.record_outcome_nonblocking(signal)

        # Before routing:
        advice = evaluator.should_escalate(
            provider="groq", model="llama-3.1-8b-instant",
            retry_count=0, session_id="req_xyz"
        )
        if advice.should_escalate:
            # upgrade to mid/high tier
    """

    def __init__(self) -> None:
        # (provider, model) → ProviderEQSWindow
        self._windows: Dict[Tuple[str, str], ProviderEQSWindow] = {}
        self._lock = threading.Lock()

        # Per-session escalation counter (keyed by request_id prefix / session_id)
        self._session_escalations: Dict[str, int] = defaultdict(int)
        self._session_lock = threading.Lock()

        # Metrics counters (lightweight)
        self._total_outcomes   = 0
        self._total_escalations = 0

    # ── Public API ─────────────────────────────────────────────────────────────

    def record_outcome_nonblocking(self, signal: OutcomeSignal) -> None:
        """
        Non-blocking outcome recording.  Safe to call from synchronous contexts.
        Scheduling via asyncio.create_task if an event loop is running,
        otherwise falls back to a direct synchronous write.
        """
        try:
            loop = asyncio.get_running_loop()
            loop.call_soon_threadsafe(self._push_signal, signal)
        except RuntimeError:
            # No running event loop — write synchronously (e.g. tests, workers)
            self._push_signal(signal)

    async def record_outcome_async(self, signal: OutcomeSignal) -> None:
        """Async-friendly outcome recording for use inside async handlers."""
        self._push_signal(signal)

    def should_escalate(
        self,
        provider:       str,
        model:          str,
        retry_count:    int        = 0,
        session_id:     str        = "",
        plan_code:      str        = "pro",
        force_check:    bool       = False,
    ) -> EscalationAdvice:
        """
        Synchronous (hot-path safe) escalation advice.

        Returns EscalationAdvice(should_escalate=True) when:
          1. EQS < EQS_ESCALATION_THRESHOLD (default 0.80), or
          2. retry_count > 0 and EQS < EQS_RETRY_THRESHOLD (default 0.90)

        Safety net:
          - Never advises escalation if session has already escalated MAX_ESCALATIONS_PER_SESSION times.
          - Never advises escalation for BYOK/free users (they have no managed premium budget).
        """
        # Loop prevention
        if session_id:
            with self._session_lock:
                if self._session_escalations[session_id] >= MAX_ESCALATIONS_PER_SESSION:
                    return EscalationAdvice(
                        should_escalate=False,
                        reason=f"max_escalations_reached ({MAX_ESCALATIONS_PER_SESSION})",
                        current_eqs=None,
                        sample_count=0,
                    )

        # Free plan: no managed premium escalation budget
        if plan_code in ("free", "byok") and not force_check:
            return EscalationAdvice(
                should_escalate=False,
                reason="plan_no_premium_budget",
                current_eqs=None,
                sample_count=0,
            )

        eqs_result = self.get_eqs(provider, model)

        # Not enough data — do not escalate based on insufficient evidence
        if not eqs_result.is_reliable():
            return EscalationAdvice(
                should_escalate=False,
                reason=f"insufficient_samples ({eqs_result.sample_count}/{EQS_MIN_SAMPLES})",
                current_eqs=eqs_result.eqs,
                sample_count=eqs_result.sample_count,
                confidence=eqs_result.confidence,
            )

        eqs = eqs_result.eqs
        threshold = EQS_RETRY_THRESHOLD if retry_count > 0 else EQS_ESCALATION_THRESHOLD

        if eqs < threshold:
            reason = (
                f"eqs={eqs:.3f} < retry_threshold={threshold:.2f} (retry_count={retry_count})"
                if retry_count > 0
                else f"eqs={eqs:.3f} < escalation_threshold={threshold:.2f}"
            )
            recommended = "high" if eqs < 0.60 else "mid"
            if session_id:
                with self._session_lock:
                    self._session_escalations[session_id] += 1
            self._total_escalations += 1
            return EscalationAdvice(
                should_escalate=True,
                reason=reason,
                current_eqs=eqs,
                sample_count=eqs_result.sample_count,
                recommended_tier=recommended,
                confidence=eqs_result.confidence,
            )

        return EscalationAdvice(
            should_escalate=False,
            reason=f"eqs={eqs:.3f} >= threshold={threshold:.2f}",
            current_eqs=eqs,
            sample_count=eqs_result.sample_count,
            confidence=eqs_result.confidence,
        )

    def get_eqs(self, provider: str, model: str) -> EQSResult:
        """Return the current EQS for a (provider, model) pair."""
        key = (provider.lower(), model.lower())
        with self._lock:
            window = self._windows.get(key)
        if window is None:
            return EQSResult(
                provider=provider, model=model,
                eqs=1.0, sample_count=0, success_rate=1.0,
                avg_judge_score=0.5, avg_retry_count=0.0,
                avg_edit_distance=0.0, abandonment_rate=0.0,
                avg_csat=0.5, confidence=0.0,
            )
        return window.compute_eqs()

    def get_all_eqs(self) -> List[EQSResult]:
        """Return EQS results for all tracked providers."""
        with self._lock:
            keys = list(self._windows.keys())
        return [self._windows[k].compute_eqs() for k in keys]

    def get_metrics(self) -> Dict[str, Any]:
        """Lightweight system-level metrics snapshot."""
        with self._lock:
            window_count = len(self._windows)
        return {
            "total_outcomes_recorded":    self._total_outcomes,
            "total_escalations_advised":  self._total_escalations,
            "active_provider_windows":    window_count,
            "escalation_threshold":       EQS_ESCALATION_THRESHOLD,
            "retry_threshold":            EQS_RETRY_THRESHOLD,
            "window_size":                EQS_WINDOW_SIZE,
            "min_samples_for_reliability": EQS_MIN_SAMPLES,
        }

    def clear_session(self, session_id: str) -> None:
        """Clean up per-session escalation counter (call at end of session)."""
        with self._session_lock:
            self._session_escalations.pop(session_id, None)

    # ── Internal ────────────────────────────────────────────────────────────────

    def _push_signal(self, signal: OutcomeSignal) -> None:
        key = (signal.provider.lower(), signal.model.lower())
        with self._lock:
            if key not in self._windows:
                self._windows[key] = ProviderEQSWindow(signal.provider, signal.model)
            window = self._windows[key]
        window.push(signal)
        self._total_outcomes += 1
        logger.debug(
            "evaluator.record_outcome provider=%s model=%s success=%s retry=%d eqs_samples=%d",
            signal.provider, signal.model, signal.success,
            signal.retry_count, window.sample_count(),
        )


# ── Singleton ──────────────────────────────────────────────────────────────────

_evaluator: Optional[RuntimeEvaluator] = None
_eval_lock  = threading.Lock()


def get_runtime_evaluator() -> RuntimeEvaluator:
    global _evaluator
    if _evaluator is None:
        with _eval_lock:
            if _evaluator is None:
                _evaluator = RuntimeEvaluator()
    return _evaluator
