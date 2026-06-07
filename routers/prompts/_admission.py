"""Admission control, AIMD, load shedding, and in-flight dedup for the prompts router."""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Optional

from services.observability import get_or_create_counter, get_or_create_gauge
from llm_service import get_llm_service_for_health
from main import PromptRequest
from governance_service import GovernanceService

import shared_state

from ._input import _normalize_target_mode

logger = logging.getLogger(__name__)

MAX_QUEUE_OLDEST_AGE_SECONDS = int(os.getenv("MAX_QUEUE_OLDEST_AGE_SECONDS", "45"))

# ── Little's Law Admission Control ───────────────────────────
LITTLE_LAW_LAMBDA = float(os.getenv("LITTLE_LAW_LAMBDA", "20.0"))
LITTLE_LAW_W      = float(os.getenv("LITTLE_LAW_W", "30.0"))
L_OVERLOADED = int(os.getenv("L_OVERLOADED", str(int(LITTLE_LAW_LAMBDA * LITTLE_LAW_W))))
L_DEGRADED   = int(os.getenv("L_DEGRADED",   str(int(L_OVERLOADED * 0.50))))

# ── AIMD Adaptive Admission Control ────────────────────────
AIMD_STEP            = float(os.getenv("AIMD_STEP",            "10"))
AIMD_DECREASE_FACTOR = float(os.getenv("AIMD_DECREASE_FACTOR", "0.875"))
AIMD_MAX             = float(os.getenv("AIMD_MAX",             str(L_OVERLOADED * 2.0)))
AIMD_MIN             = float(os.getenv("AIMD_MIN",             "50"))
AIMD_TICK_INTERVAL   = float(os.getenv("AIMD_TICK_INTERVAL",   "60"))

_AIMD_LAST_TICK: float = 0.0
_AIMD_TICK_LOCK = asyncio.Lock()

_LOAD_METRICS_CACHE: dict = {"data": None, "timestamp": 0.0}
_LOAD_METRICS_LOCK = asyncio.Lock()

# ── Prometheus counters for admission decisions ─────────────────
ADMISSION_COST_REJECTED = get_or_create_counter(
    "admission_cost_rejected_total",
    "Requests rejected at admission because estimated cost would exceed budget",
)
DEDUP_HIT_TOTAL = get_or_create_counter(
    "dedup_hit_total",
    "In-flight dedup hits (duplicate requests joined an existing job)",
)
AIMD_LEVEL = get_or_create_gauge(
    "aimd_effective_limit",
    "Current adaptive overload limit (L_effective) maintained by AIMD",
)

AGENT_RUN_TIMEOUT_SECONDS = float(os.getenv("AGENT_RUN_TIMEOUT_SECONDS", "20"))


async def _get_system_load_tier() -> str:
    if not shared_state.redis_client:
        return "normal"

    now = time.time()
    if _LOAD_METRICS_CACHE["data"] and (now - _LOAD_METRICS_CACHE["timestamp"]) < 0.1:
        metrics = _LOAD_METRICS_CACHE["data"]
    else:
        async with _LOAD_METRICS_LOCK:
            if _LOAD_METRICS_CACHE["data"] and (now - _LOAD_METRICS_CACHE["timestamp"]) < 0.1:
                metrics = _LOAD_METRICS_CACHE["data"]
            else:
                try:
                    pipe = shared_state.redis_client.pipeline()
                    pipe.llen("q_fast_stream")
                    pipe.llen("q_heavy_analyze")
                    pipe.zcard("active_jobs_zset")
                    pipe.zrange("active_jobs_zset", 0, 0, withscores=True)
                    pipe.get("adaptive:L_overloaded")  # AIMD adaptive limit
                    results = await asyncio.wait_for(pipe.execute(), timeout=1.0)

                    fast_q = int(results[0] or 0)
                    heavy_q = int(results[1] or 0)
                    total_active = int(results[2] or 0)
                    oldest_age = 0.0
                    old_job = results[3]
                    if old_job:
                        _, timestamp = old_job[0]
                        oldest_age = now - timestamp

                    raw_adaptive = results[4]
                    L_eff = float(raw_adaptive) if raw_adaptive else float(L_OVERLOADED)

                    total = fast_q + heavy_q + total_active
                    metrics = {"total": total, "oldest_age": oldest_age, "L_eff": L_eff}
                    _LOAD_METRICS_CACHE["data"] = metrics
                    _LOAD_METRICS_CACHE["timestamp"] = now

                    # Fire AIMD tick as a non-blocking background task
                    asyncio.create_task(_aimd_tick(total))

                except Exception as exc:
                    logger.warning("Load check failed, falling back to normal: %s", exc)
                    return "normal"

    total = metrics["total"]
    oldest_age = metrics["oldest_age"]
    L_eff = metrics.get("L_eff", float(L_OVERLOADED))
    L_deg = L_eff * 0.50

    if total > L_eff or oldest_age > MAX_QUEUE_OLDEST_AGE_SECONDS:
        return "overloaded"
    if total > L_deg or oldest_age > (MAX_QUEUE_OLDEST_AGE_SECONDS * 0.5):
        return "degraded"
    return "normal"


def _providers_available() -> bool:
    llm_health = get_llm_service_for_health()
    return any(
        [
            llm_health.is_groq_available(),
            llm_health.is_openai_available(),
            llm_health.is_claude_available(),
            llm_health.is_gemini_available(),
            llm_health.is_ollama_available(),
        ]
    )


# ── AIMD tick ───────────────────────────────────────────────

async def _aimd_tick(current_total: int) -> None:
    """AIMD: additive increase / multiplicative decrease for adaptive L_overloaded.
    Uses a Redis distributed lock so only one replica fires per interval."""
    global _AIMD_LAST_TICK
    now = time.time()
    if now - _AIMD_LAST_TICK < AIMD_TICK_INTERVAL:
        return
    # Local guard passed -- try distributed lock
    r = shared_state.redis_client
    if not r:
        return
    try:
        # Distributed lock: only one replica adjusts per interval
        acquired = await asyncio.wait_for(
            r.set("aimd:tick_lock", "1", nx=True, ex=int(AIMD_TICK_INTERVAL)),
            timeout=0.3,
        )
        if not acquired:
            _AIMD_LAST_TICK = now  # avoid retrying locally until interval passes
            return
    except Exception:
        return

    async with _AIMD_TICK_LOCK:
        _AIMD_LAST_TICK = now

    try:
        raw = await asyncio.wait_for(r.get("adaptive:L_overloaded"), timeout=0.5)
        L_eff = float(raw) if raw else float(L_OVERLOADED)

        if current_total > L_eff * 0.80:           # congestion signal
            L_eff = max(AIMD_MIN, L_eff * AIMD_DECREASE_FACTOR)
            logger.info(
                "AIMD ↓ decrease: new L_eff=%.0f (total=%d, trigger=%.0f)",
                L_eff, current_total, L_eff / AIMD_DECREASE_FACTOR,
            )
        else:                                       # clean window
            L_eff = min(AIMD_MAX, L_eff + AIMD_STEP)
            logger.debug("AIMD ↑ increase: new L_eff=%.0f", L_eff)

        await r.set("adaptive:L_overloaded", L_eff, ex=300)
        AIMD_LEVEL.set(L_eff)
    except Exception as exc:
        logger.debug("AIMD tick error: %s", exc)


# ── In-flight dedup helpers ───────────────────────────────────

async def _try_claim_inflight(cache_key: str, job_lifetime: int = 35) -> bool:
    """Claim the in-flight slot for cache_key via SET NX.
    Returns True if we are the first (proceed), False if a duplicate is already running."""
    r = shared_state.redis_client
    if not r:
        return True  # no Redis -> no dedup, always proceed
    try:
        acquired = await asyncio.wait_for(
            r.set(f"inflight:{cache_key}", "1", nx=True, ex=job_lifetime),
            timeout=0.3,
        )
        return bool(acquired)
    except Exception:
        return True  # Redis timeout -> fail open


async def _release_inflight(cache_key: str) -> None:
    """Release the in-flight slot and PUBLISH a wakeup message to duplicate waiters."""
    r = shared_state.redis_client
    if not r:
        return
    try:
        await r.delete(f"inflight:{cache_key}")
        await r.publish(f"channel:result:{cache_key}", "done")
    except Exception:
        pass


# ── Per-request cost estimate ─────────────────────────────────

def _estimate_admission_cost(prompt_request: PromptRequest) -> float:
    """Heuristic pre-admission cost estimate in USD.
    Over-estimates output tokens by ~20 % as a safety margin."""
    from services.costing import compute_cost_usd
    in_tokens = max(1, len((prompt_request.raw_prompt or "").strip()) // 4)
    # Worst-case output by mode
    out_tokens = {"fast": 300, "pro": 700, "architect": 1200}.get(
        _normalize_target_mode(prompt_request.target_mode), 700
    )
    model = prompt_request.model_name or "llama-3.1-8b-instant"
    return compute_cost_usd(model, in_tokens, out_tokens)


# ── Priority resolution ───────────────────────────────────────

async def _get_user_priority(user_id: int) -> str:
    """Returns 'high' for Pro/Business plan users, 'normal' for all others.
    Result is Redis-cached for 60 s to avoid a DB round-trip on every request."""
    r = shared_state.redis_client
    redis_key = f"user_priority:{user_id}"
    if r:
        try:
            cached = await asyncio.wait_for(r.get(redis_key), timeout=0.2)
            if cached:
                return str(cached)
        except Exception:
            pass

    priority = "normal"
    try:
        from database.models import AsyncSessionLocal, Plan
        from sqlalchemy import select
        async with AsyncSessionLocal() as db:
            governance = GovernanceService(db)
            sub = await governance.get_or_create_subscription(user_id)
            plan_result = await db.execute(select(Plan).filter(Plan.id == sub.plan_id))
            plan = plan_result.scalars().first()
            if plan:
                from services.plan_config import plan_from_db_code
                if plan_from_db_code(plan.code) in {"pro", "team"}:
                    priority = "high"
    except Exception as exc:
        logger.debug("Priority lookup failed for user %s: %s", user_id, exc)

    if r:
        try:
            await r.set(redis_key, priority, ex=60)
        except Exception:
            pass
    return priority
