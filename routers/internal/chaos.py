"""
routers/internal/chaos.py
─────────────────────────
Internal chaos injection endpoints -- only active when CHAOS_ENABLED=true.
Called by chaos/chaos_runner.py to simulate infrastructure failures
against the staging / production-mirror environment.

All endpoints require:
  - X-API-Key header (same as normal API)
  - X-Chaos-Token header (separate secret -- prevents accidental activation)
  - CHAOS_ENABLED=true env var (double gate -- prevents prod accidents)
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/chaos", tags=["chaos"])

_CHAOS_TOKEN = os.getenv("CHAOS_TOKEN", "")
_CHAOS_ENABLED = os.getenv("CHAOS_ENABLED", "false").lower() in ("1", "true", "yes")

# Runtime state: flags that other services read to simulate failures
_chaos_state: dict = {
    "db_failover_active": False,
    "redis_queue_dead": False,
    "redis_cache_dead": False,
    "llm_delay_ms": 0,
    "llm_blackhole": False,
}


def get_chaos_state() -> dict:
    """Read by LLM clients, Redis wrappers, and DB layer to honour injected faults."""
    return _chaos_state


def _guard(chaos_token: str) -> None:
    """Raise 403 if chaos mode is not enabled or token is wrong."""
    if not _CHAOS_ENABLED:
        raise HTTPException(
            status_code=403,
            detail="Chaos endpoints disabled. Set CHAOS_ENABLED=true in staging only.",
        )
    if not _CHAOS_TOKEN or chaos_token != _CHAOS_TOKEN:
        raise HTTPException(status_code=403, detail="Invalid X-Chaos-Token")


# ── State inspection ─────────────────────────────────────────────

@router.get("/state")
async def get_state(x_chaos_token: Annotated[str, Header()] = ""):
    _guard(x_chaos_token)
    return {"chaos_state": _chaos_state, "chaos_enabled": _CHAOS_ENABLED}


@router.post("/reset")
async def reset_all(x_chaos_token: Annotated[str, Header()] = ""):
    """Clear all active chaos injections -- call after each experiment."""
    _guard(x_chaos_token)
    for key in _chaos_state:
        if isinstance(_chaos_state[key], bool):
            _chaos_state[key] = False
        elif isinstance(_chaos_state[key], int):
            _chaos_state[key] = 0
    logger.warning("CHAOS: all faults reset")
    return {"status": "reset", "chaos_state": _chaos_state}


# ── Experiment 1: DB Failover ────────────────────────────────────

@router.post("/db-failover")
async def inject_db_failover(x_chaos_token: Annotated[str, Header()] = ""):
    """Signal a DB failover. The app must reconnect via SQLAlchemy pool recycling."""
    _guard(x_chaos_token)
    _chaos_state["db_failover_active"] = True
    logger.warning("CHAOS: db_failover_active=True -- DB connections will be reset")

    # Simulate reconnect delay (HA takeover takes ~10-30s)
    async def _restore():
        await asyncio.sleep(25)
        _chaos_state["db_failover_active"] = False
        logger.warning("CHAOS: db_failover_active=False -- DB restored")

    asyncio.create_task(_restore())
    return {"injected": "db_failover", "restore_in_seconds": 25}


# ── Experiment 2: Redis Queue Kill ───────────────────────────────

class DurationPayload(BaseModel):
    duration_s: int = 30


@router.post("/redis-queue-kill")
async def inject_redis_queue_kill(
    payload: DurationPayload = DurationPayload(),
    x_chaos_token: Annotated[str, Header()] = "",
):
    _guard(x_chaos_token)
    _chaos_state["redis_queue_dead"] = True
    logger.warning("CHAOS: redis_queue_dead=True for %ds", payload.duration_s)

    async def _restore():
        await asyncio.sleep(payload.duration_s)
        _chaos_state["redis_queue_dead"] = False
        logger.warning("CHAOS: redis_queue_dead=False")

    asyncio.create_task(_restore())
    return {"injected": "redis_queue_kill", "restore_in_seconds": payload.duration_s}


# ── Experiment 3: Redis Cache Kill ───────────────────────────────

@router.post("/redis-cache-kill")
async def inject_redis_cache_kill(
    payload: DurationPayload = DurationPayload(),
    x_chaos_token: Annotated[str, Header()] = "",
):
    _guard(x_chaos_token)
    _chaos_state["redis_cache_dead"] = True
    logger.warning("CHAOS: redis_cache_dead=True for %ds", payload.duration_s)

    async def _restore():
        await asyncio.sleep(payload.duration_s)
        _chaos_state["redis_cache_dead"] = False
        logger.warning("CHAOS: redis_cache_dead=False")

    asyncio.create_task(_restore())
    return {"injected": "redis_cache_kill", "restore_in_seconds": payload.duration_s}


# ── Experiment 4: LLM Latency Injection ─────────────────────────

class LLMLatencyPayload(BaseModel):
    delay_ms: int = 4000
    duration_s: int = 60


@router.post("/llm-latency")
async def inject_llm_latency(
    payload: LLMLatencyPayload = LLMLatencyPayload(),
    x_chaos_token: Annotated[str, Header()] = "",
):
    _guard(x_chaos_token)
    _chaos_state["llm_delay_ms"] = payload.delay_ms
    logger.warning("CHAOS: llm_delay_ms=%d for %ds", payload.delay_ms, payload.duration_s)

    async def _restore():
        await asyncio.sleep(payload.duration_s)
        _chaos_state["llm_delay_ms"] = 0
        logger.warning("CHAOS: llm_delay_ms=0 (restored)")

    asyncio.create_task(_restore())
    return {
        "injected": "llm_latency",
        "delay_ms": payload.delay_ms,
        "restore_in_seconds": payload.duration_s,
    }


# ── Experiment 5: LLM Blackhole ──────────────────────────────────

@router.post("/llm-blackhole")
async def inject_llm_blackhole(
    payload: DurationPayload = DurationPayload(),
    x_chaos_token: Annotated[str, Header()] = "",
):
    """Drop all LLM provider responses -- tests fallback chain exhaustion."""
    _guard(x_chaos_token)
    _chaos_state["llm_blackhole"] = True
    logger.warning("CHAOS: llm_blackhole=True for %ds", payload.duration_s)

    async def _restore():
        await asyncio.sleep(payload.duration_s)
        _chaos_state["llm_blackhole"] = False
        logger.warning("CHAOS: llm_blackhole=False (restored)")

    asyncio.create_task(_restore())
    return {"injected": "llm_blackhole", "restore_in_seconds": payload.duration_s}
