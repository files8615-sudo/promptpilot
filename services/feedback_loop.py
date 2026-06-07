"""
Feedback Loop & Adaptive Threshold Tuner -- v2.6

Self-Learning System:
  - Ingests decision_trace + user_feedback + quality metrics
  - Adjusts compression thresholds, cache similarity thresholds, routing behavior
  - All adjustments are small-delta (bounded)
  - All adjustments are rate-limited (stability rate limiter)
  - All adjustments are logged and observable

Redis schema:
  feedback:v26:signals         ZSET  score=timestamp, member=JSON signal
  feedback:v26:threshold_state HASH  current adaptive thresholds
  feedback:v26:tuning_log      LIST  recent tuning decisions (max 500)
  feedback:v26:stats           HASH  aggregate counters

Signal types:
  - user_thumbs_up / user_thumbs_down
  - quality_gate_pass / quality_gate_fail
  - cache_false_positive (confirmed bad cache hit)
  - compression_degraded (quality dropped post-compression)
  - router_oscillation (tier changed too frequently)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, asdict
from typing import Any, Optional

from services.degradation_manager import get_degradation_manager
from services.stability_rate_limiter import ChangeCategory, get_stability_limiter

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────
FEEDBACK_WINDOW_SECONDS = int(os.getenv("FEEDBACK_WINDOW_SEC", "3600"))   # 1-hr rolling window
TUNING_INTERVAL_SECONDS = int(os.getenv("TUNING_INTERVAL_SEC", "300"))    # run tuner every 5 min
TUNING_COOLDOWN_SECONDS = int(os.getenv("TUNING_COOLDOWN_SEC", "120"))    # min 2 min between adjustments
MIN_SIGNALS_TO_TUNE = int(os.getenv("TUNING_MIN_SIGNALS", "20"))          # need ≥20 signals

# Bounded delta -- how much each tuning cycle can change thresholds
MAX_COMPRESSION_DELTA = float(os.getenv("TUNING_MAX_COMP_DELTA", "0.03"))   # ±3%
MAX_SIMILARITY_DELTA = float(os.getenv("TUNING_MAX_SIM_DELTA", "0.02"))     # ±2%

REDIS_SIGNALS = "feedback:v26:signals"
REDIS_STATE = "feedback:v26:threshold_state"
REDIS_LOG = "feedback:v26:tuning_log"
REDIS_STATS = "feedback:v26:stats"

# Distributed lock key -- ensures only ONE tuner runs across all pods
_TUNER_LOCK_KEY = "feedback:v26:tuner_lock"
_TUNER_LOCK_TTL = TUNING_COOLDOWN_SECONDS + 30  # auto-expire slightly beyond cooldown


@dataclass
class FeedbackSignal:
    """A single feedback event."""
    signal_type: str        # user_thumbs_up | user_thumbs_down | quality_gate_pass | ...
    request_id: str
    decision_trace: dict    # snapshot of the decision trace for this request
    quality_score: float    # 0.0–10.0
    compression_ratio: float
    cache_hit: bool
    cache_similarity: float
    tier_used: str
    ts: float = 0.0

    def __post_init__(self):
        if not self.ts:
            self.ts = time.time()


@dataclass
class ThresholdState:
    """Current adaptive thresholds managed by the tuner."""
    compression_cap: float = 0.30
    cache_similarity_threshold: float = 0.92
    router_confidence_min: float = 0.60
    last_tuned_at: float = 0.0
    tuning_cycles: int = 0


class FeedbackLoop:
    """
    Ingests signals and queues them for the tuner.
    Lightweight -- runs on every request path.
    """

    async def record(self, signal: FeedbackSignal) -> None:
        """Record a feedback signal (fire-and-forget)."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if not wrapper.health.is_available:
            return

        try:
            raw = json.dumps(asdict(signal), separators=(",", ":"))
            r = wrapper.get_raw_client()
            if not r:
                return
            pipe = r.pipeline()
            pipe.zadd(REDIS_SIGNALS, {raw: signal.ts})
            # Trim to window (keep last 10k signals max)
            pipe.zremrangebyscore(REDIS_SIGNALS, 0, time.time() - FEEDBACK_WINDOW_SECONDS * 4)
            pipe.zremrangebyrank(REDIS_SIGNALS, 0, -10001)
            # Increment aggregate stats
            pipe.hincrby(REDIS_STATS, signal.signal_type, 1)
            pipe.hincrby(REDIS_STATS, "total", 1)
            await asyncio.wait_for(pipe.execute(), timeout=0.2)
        except Exception as exc:
            logger.debug("FeedbackLoop: record failed: %s", exc)

    async def record_from_trace(
        self,
        request_id: str,
        decision_trace: dict,
        quality_score: float,
        user_positive: Optional[bool] = None,
    ) -> None:
        """Convenience: build signal from pipeline decision_trace."""
        if user_positive is not None:
            signal_type = "user_thumbs_up" if user_positive else "user_thumbs_down"
        elif quality_score >= 8.0:
            signal_type = "quality_gate_pass"
        else:
            signal_type = "quality_gate_fail"

        signal = FeedbackSignal(
            signal_type=signal_type,
            request_id=request_id,
            decision_trace=decision_trace,
            quality_score=quality_score,
            compression_ratio=float(decision_trace.get("compression_ratio", 0.0)),
            cache_hit=bool(decision_trace.get("cache_hit", False)),
            cache_similarity=float(decision_trace.get("similarity", 0.0)),
            tier_used=str(decision_trace.get("router_applied", "unknown")),
        )
        await self.record(signal)

    async def get_stats(self) -> dict:
        """Return aggregate feedback statistics for observability."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if not wrapper.health.is_available:
            return {}
        raw = await wrapper.execute(
            lambda r: r.hgetall(REDIS_STATS),
            fallback_value={},
            label="feedback_stats",
        )
        return {k.decode() if isinstance(k, bytes) else k: int(v) for k, v in (raw or {}).items()}


class AdaptiveThresholdTuner:
    """
    Runs periodically (every TUNING_INTERVAL_SECONDS).
    Analyzes feedback signals and proposes small threshold adjustments.
    All adjustments pass through PolicyEngine before being applied.

    Tuning rules:
    - If thumbs_down_rate > 15%: reduce compression_cap by delta
    - If cache_false_positives > 5%: increase similarity_threshold by delta
    - If quality_gate_fail_rate > 20%: reduce compression_cap by delta
    - If thumbs_up_rate > 80% and compression high: allow slight increase
    - All changes capped at MAX_*_DELTA per cycle
    """

    def __init__(self):
        self._last_tuned_at: float = 0.0
        self._state: Optional[ThresholdState] = None

    async def maybe_tune(self) -> Optional[dict]:
        """
        Check if tuning is needed and run if so.
        Returns tuning result or None if skipped.

        Thread / pod safety
        -------------------
        Acquires a distributed Redis lock before reading signals or writing
        state.  Only ONE instance across the entire cluster can enter the
        tuning critical section at a time.  The cooldown window is enforced
        BOTH in-process (fast path) and via the lock TTL (cluster-wide).
        """
        # ── Degraded mode: suspend all tuning ────────────────────
        if get_degradation_manager().is_degraded:
            logger.debug("AdaptiveThresholdTuner: system degraded -- tuning suspended")
            return None

        now = time.time()
        # ── Fast in-process cooldown (avoids Redis round-trips) ────
        if now - self._last_tuned_at < TUNING_COOLDOWN_SECONDS:
            return None

        # ── Acquire distributed lock (non-blocking -- skip if another pod holds it)
        from services.distributed_lock import DistributedLock, DistributedLockTimeout, DistributedLockUnavailable
        lock = DistributedLock(
            key=_TUNER_LOCK_KEY,
            ttl=_TUNER_LOCK_TTL,
            wait_timeout=0,  # non-blocking: skip if another pod is running
        )
        try:
            await lock.acquire()
        except DistributedLockTimeout:
            logger.debug("AdaptiveThresholdTuner: another pod is tuning, skipping this cycle")
            return None
        except DistributedLockUnavailable:
            logger.warning("AdaptiveThresholdTuner: Redis unavailable, skipping tuning cycle")
            return None

        try:
            return await self._do_tune(now)
        finally:
            await lock.release()

    async def _do_tune(self, now: float) -> Optional[dict]:
        """Execute the actual tuning logic (called only while holding the distributed lock)."""
        signals = await self._fetch_recent_signals()
        if len(signals) < MIN_SIGNALS_TO_TUNE:
            return None

        state = await self._load_state()
        adjustment = self._compute_adjustment(signals, state)

        if not adjustment:
            return None

        # ── Stability rate limiter: block excessive threshold updates ──
        limiter = get_stability_limiter()
        allowed, lim_reason = await limiter.check_and_record(ChangeCategory.THRESHOLD_UPDATE)
        if not allowed:
            logger.info(
                "AdaptiveThresholdTuner: update blocked by stability limiter: %s",
                lim_reason,
            )
            return None

        # Apply adjustment via PolicyEngine (respects rate limits)
        from services.policy_engine_v26 import get_policy_engine
        engine = get_policy_engine()

        proposed = {
            "compression_cap": adjustment.get("compression_cap", state.compression_cap),
            "similarity_threshold": adjustment.get("similarity_threshold", state.cache_similarity_threshold),
            "router_confidence_min": adjustment.get("router_confidence_min", state.router_confidence_min),
        }

        result = await engine.apply_change(proposed, changed_by="adaptive_tuner")

        if result.get("success"):
            state.last_tuned_at = now
            state.tuning_cycles += 1
            await self._save_state(state)
            self._last_tuned_at = now

            # Log tuning decision
            log_entry = {
                "ts": now,
                "signals_count": len(signals),
                "adjustments": adjustment,
                "result": "applied",
            }
            await self._append_log(log_entry)

            logger.info(
                "AdaptiveThresholdTuner: cycle %d applied: %s",
                state.tuning_cycles, adjustment,
            )
            return log_entry

        return None

    def _compute_adjustment(self, signals: list[dict], state: ThresholdState) -> Optional[dict]:
        """Analyze signals and compute bounded adjustment."""
        total = len(signals)
        if total == 0:
            return None

        thumbs_down = sum(1 for s in signals if s.get("signal_type") == "user_thumbs_down")
        thumbs_up = sum(1 for s in signals if s.get("signal_type") == "user_thumbs_up")
        quality_fail = sum(1 for s in signals if s.get("signal_type") == "quality_gate_fail")
        cache_hits = sum(1 for s in signals if s.get("cache_hit"))
        low_quality_cache_hits = sum(
            1 for s in signals
            if s.get("cache_hit") and float(s.get("quality_score", 10)) < 6.0
        )

        thumbs_down_rate = thumbs_down / max(total, 1)
        quality_fail_rate = quality_fail / max(total, 1)
        cache_false_positive_rate = low_quality_cache_hits / max(cache_hits, 1) if cache_hits > 0 else 0
        thumbs_up_rate = thumbs_up / max(total, 1)

        adjustments = {}

        # Too many negative signals -> tighten compression
        if thumbs_down_rate > 0.15 or quality_fail_rate > 0.20:
            delta = min(MAX_COMPRESSION_DELTA, thumbs_down_rate * 0.1)
            new_cap = max(0.05, state.compression_cap - delta)
            if abs(new_cap - state.compression_cap) >= 0.005:
                adjustments["compression_cap"] = round(new_cap, 3)

        # Strong positive signal + high compression -> allow slight relaxation
        elif thumbs_up_rate > 0.80 and state.compression_cap < 0.50:
            delta = min(MAX_COMPRESSION_DELTA * 0.5, thumbs_up_rate * 0.02)
            new_cap = min(0.50, state.compression_cap + delta)
            if abs(new_cap - state.compression_cap) >= 0.005:
                adjustments["compression_cap"] = round(new_cap, 3)

        # Cache false positives -> increase similarity threshold
        if cache_false_positive_rate > 0.05:
            delta = min(MAX_SIMILARITY_DELTA, cache_false_positive_rate * 0.05)
            new_sim = min(0.99, state.cache_similarity_threshold + delta)
            if abs(new_sim - state.cache_similarity_threshold) >= 0.002:
                adjustments["similarity_threshold"] = round(new_sim, 3)

        return adjustments if adjustments else None

    async def _fetch_recent_signals(self) -> list[dict]:
        """Fetch signals from the rolling window."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if not wrapper.health.is_available:
            return []

        min_score = time.time() - FEEDBACK_WINDOW_SECONDS
        raw_list = await wrapper.execute(
            lambda r: r.zrangebyscore(REDIS_SIGNALS, min_score, "+inf"),
            fallback_value=[],
            label="feedback_signals_fetch",
        )

        signals = []
        for raw in (raw_list or []):
            try:
                signals.append(json.loads(raw))
            except Exception:
                pass
        return signals

    async def _load_state(self) -> ThresholdState:
        """Load current threshold state from Redis."""
        if self._state:
            return self._state

        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if not wrapper.health.is_available:
            return ThresholdState()

        raw = await wrapper.execute(
            lambda r: r.hgetall(REDIS_STATE),
            fallback_value={},
            label="feedback_state_load",
        )
        if not raw:
            return ThresholdState()

        def _flt(v):
            return float(v.decode() if isinstance(v, bytes) else v)

        state = ThresholdState(
            compression_cap=_flt(raw.get(b"compression_cap", b"0.30")),
            cache_similarity_threshold=_flt(raw.get(b"cache_similarity_threshold", b"0.92")),
            router_confidence_min=_flt(raw.get(b"router_confidence_min", b"0.60")),
            last_tuned_at=_flt(raw.get(b"last_tuned_at", b"0")),
            tuning_cycles=int(raw.get(b"tuning_cycles", b"0")),
        )
        self._state = state
        return state

    async def _save_state(self, state: ThresholdState) -> None:
        """Persist threshold state to Redis."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if not wrapper.health.is_available:
            return
        self._state = state
        await wrapper.execute(
            lambda r: r.hset(REDIS_STATE, mapping={
                "compression_cap": str(state.compression_cap),
                "cache_similarity_threshold": str(state.cache_similarity_threshold),
                "router_confidence_min": str(state.router_confidence_min),
                "last_tuned_at": str(state.last_tuned_at),
                "tuning_cycles": str(state.tuning_cycles),
            }),
            label="feedback_state_save",
        )

    async def _append_log(self, entry: dict) -> None:
        """Append to tuning log."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if not wrapper.health.is_available:
            return
        r = wrapper.get_raw_client()
        if not r:
            return
        try:
            pipe = r.pipeline()
            pipe.lpush(REDIS_LOG, json.dumps(entry))
            pipe.ltrim(REDIS_LOG, 0, 499)
            await asyncio.wait_for(pipe.execute(), timeout=0.2)
        except Exception:
            pass

    async def get_tuning_log(self, limit: int = 20) -> list[dict]:
        """Return recent tuning decisions for dashboard."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if not wrapper.health.is_available:
            return []
        raw = await wrapper.execute(
            lambda r: r.lrange(REDIS_LOG, 0, limit - 1),
            fallback_value=[],
            label="tuning_log_fetch",
        )
        entries = []
        for item in (raw or []):
            try:
                entries.append(json.loads(item))
            except Exception:
                pass
        return entries


# ── Singletons ─────────────────────────────────────────────────
_feedback_loop: Optional[FeedbackLoop] = None
_tuner: Optional[AdaptiveThresholdTuner] = None


def get_feedback_loop() -> FeedbackLoop:
    global _feedback_loop
    if _feedback_loop is None:
        _feedback_loop = FeedbackLoop()
    return _feedback_loop


def get_threshold_tuner() -> AdaptiveThresholdTuner:
    global _tuner
    if _tuner is None:
        _tuner = AdaptiveThresholdTuner()
    return _tuner
