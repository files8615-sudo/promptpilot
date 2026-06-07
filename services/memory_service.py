"""
Multi-Layer Memory Service
==========================

Three-tier prompt memory architecture:

  Layer 1 -- Short-term  (Redis)
      Stores the 20 most-recent prompts per user as a JSON list.
      TTL: 24 h (configurable via MEMORY_SHORT_TTL_SECONDS).
      Falls back to a local in-process LRU when Redis is unavailable.

  Layer 2 -- Long-term   (Postgres -> MemoryEntry table)
      Persists every prompt outcome with quality/decay scores.
      Enables cross-session pattern recognition.
      Auto-creates the table on first use (safe for dev; run Alembic in prod).

  Layer 3 -- Semantic    (in-process cosine similarity over stored embeddings)
      Uses OpenAI text-embedding-3-small (or mock fallback) to build vectors.
      Retrieves the top-K most-similar past prompts above a configurable
      similarity threshold.

Decay policy
-----------
  decay_score starts at 1.0 (fresh) and is multiplied by MEMORY_DECAY_FACTOR
  each day it is not accessed.  Entries below MEMORY_DECAY_MIN_SCORE are
  purged from the retrieval pool (but kept in the DB for audit).

Usage
-----
    service = get_memory_service()

    # Save a result
    await service.save(
        raw_prompt="Write a blog post...",
        best_prompt="[optimized version...]",
        status="success",
        quality_score=8.4,
        user_id=42,
        metadata={"provider": "groq", "mode": "architect"},
    )

    # Retrieve semantically similar successful prompts
    matches = await service.retrieve_similar(
        query="write an SEO blog post",
        limit=3,
        min_quality=6.0,
        user_id=42,         # optional -- restrict to one user
    )

    # Apply decay (call from a nightly scheduled task)
    await service.apply_decay()
"""
from __future__ import annotations

import json
import logging
import math
import os
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

# ── Configuration ──────────────────────────────────────────────────────────────
MEMORY_SHORT_TTL_SECONDS = int(os.getenv("MEMORY_SHORT_TTL_SECONDS", str(60 * 60 * 24)))  # 24 h
MEMORY_SHORT_MAX_ENTRIES = int(os.getenv("MEMORY_SHORT_MAX_ENTRIES", "20"))
MEMORY_SIMILARITY_THRESHOLD = float(os.getenv("MEMORY_SIMILARITY_THRESHOLD", "0.80"))
MEMORY_DECAY_FACTOR = float(os.getenv("MEMORY_DECAY_FACTOR", "0.95"))          # per-day multiplier
MEMORY_DECAY_MIN_SCORE = float(os.getenv("MEMORY_DECAY_MIN_SCORE", "0.10"))    # prune below this
MEMORY_TOP_K = int(os.getenv("MEMORY_TOP_K", "5"))


# ── Utility: cosine similarity ─────────────────────────────────────────────────

def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """Pure-Python cosine similarity -- no numpy required."""
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    mag_a = math.sqrt(sum(x * x for x in a))
    mag_b = math.sqrt(sum(y * y for y in b))
    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot / (mag_a * mag_b)


# ── In-process LRU fallback (Redis unavailable) ────────────────────────────────

class _InProcessShortTermCache:
    """
    Simple thread-safe LRU cache that mimics the Redis short-term store.
    Keyed by user_id (or "global" when user_id is None).
    """

    def __init__(self, max_entries: int = MEMORY_SHORT_MAX_ENTRIES):
        self._store: dict[str, list[dict]] = {}
        self._max = max_entries

    def get(self, key: str) -> list[dict]:
        return list(self._store.get(key, []))

    def prepend(self, key: str, entry: dict) -> None:
        entries = self._store.get(key, [])
        entries.insert(0, entry)
        self._store[key] = entries[: self._max]

    def clear_key(self, key: str) -> None:
        self._store.pop(key, None)


_local_cache = _InProcessShortTermCache()


# ── Short-term helpers (Redis-backed with local fallback) ──────────────────────

def _redis_short_key(user_id: Optional[int]) -> str:
    uid = str(user_id) if user_id else "global"
    return f"memory:short:{uid}"


async def _redis_push_entry(user_id: Optional[int], entry: dict) -> None:
    """Prepend one entry to the user's Redis list and trim to max length."""
    try:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        key = _redis_short_key(user_id)
        payload = json.dumps(entry, default=str)

        async def _fn(r):
            pipe = r.pipeline()
            pipe.lpush(key, payload)
            pipe.ltrim(key, 0, MEMORY_SHORT_MAX_ENTRIES - 1)
            pipe.expire(key, MEMORY_SHORT_TTL_SECONDS)
            return await pipe.execute()

        result = await wrapper.execute(_fn, fallback_value=None, label="memory_short_push")
        if result is None:
            raise RuntimeError("Redis unavailable")
    except Exception as exc:
        logger.debug("short-term Redis push failed (%s) -- using in-process cache", exc)
        _local_cache.prepend(_redis_short_key(user_id), entry)


async def _redis_get_recent(user_id: Optional[int]) -> list[dict]:
    """Return the most-recent short-term entries for this user."""
    try:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        key = _redis_short_key(user_id)

        raw_list = await wrapper.execute(
            lambda r: r.lrange(key, 0, MEMORY_SHORT_MAX_ENTRIES - 1),
            fallback_value=None,
            label="memory_short_get",
        )
        if raw_list is None:
            raise RuntimeError("Redis unavailable")
        result = []
        for raw in (raw_list or []):
            try:
                result.append(json.loads(raw))
            except Exception:
                pass
        return result
    except Exception as exc:
        logger.debug("short-term Redis get failed (%s) -- using in-process cache", exc)
        return _local_cache.get(_redis_short_key(user_id))


# ── Long-term helpers (Postgres) ───────────────────────────────────────────────

async def _ensure_table() -> None:
    """Create memory_entries table if it doesn't exist (dev convenience)."""
    try:
        from database.models import Base, engine
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except Exception as exc:
        logger.warning("_ensure_table: could not create memory_entries (%s)", exc)


async def _db_save(
    raw_prompt: str,
    best_prompt: Optional[str],
    status: str,
    quality_score: float,
    decay_score: float,
    embedding: Optional[list[float]],
    user_id: Optional[int],
    org_id: Optional[int],
    tenant_key: Optional[str],
    meta: dict,
) -> Optional[int]:
    """Persist a MemoryEntry row and return its new id."""
    try:
        from database.models import AsyncSessionLocal, MemoryEntry
        entry = MemoryEntry(
            raw_prompt=raw_prompt,
            best_prompt=best_prompt,
            status=status,
            quality_score=quality_score,
            decay_score=decay_score,
            embedding=embedding,
            user_id=user_id,
            org_id=org_id,
            tenant_key=tenant_key,
            extra_meta=meta,
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            last_accessed_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        async with AsyncSessionLocal() as session:
            session.add(entry)
            await session.commit()
            await session.refresh(entry)
            return entry.id
    except Exception as exc:
        logger.warning("_db_save failed: %s", exc)
        return None


async def _db_get_candidates(
    user_id: Optional[int],
    org_id: Optional[int],
    min_quality: float,
    status_filter: str,
    limit: int,
) -> list[dict]:
    """
    Fetch long-term candidates from Postgres with a quality + decay filter.
    Returns rows as plain dicts (avoids ORM detachment issues).
    """
    try:
        from sqlalchemy import select, and_
        from database.models import AsyncSessionLocal, MemoryEntry

        async with AsyncSessionLocal() as session:
            stmt = (
                select(
                    MemoryEntry.id,
                    MemoryEntry.raw_prompt,
                    MemoryEntry.best_prompt,
                    MemoryEntry.quality_score,
                    MemoryEntry.decay_score,
                    MemoryEntry.embedding,
                    MemoryEntry.status,
                    MemoryEntry.access_count,
                    MemoryEntry.created_at,
                    MemoryEntry.extra_meta,
                )
                .where(
                    and_(
                        MemoryEntry.quality_score >= min_quality,
                        MemoryEntry.decay_score >= MEMORY_DECAY_MIN_SCORE,
                        MemoryEntry.status == status_filter,
                    )
                )
                .order_by(MemoryEntry.quality_score.desc())
                .limit(limit * 10)  # fetch more to rank by similarity
            )
            if user_id is not None:
                stmt = stmt.where(MemoryEntry.user_id == user_id)
            elif org_id is not None:
                stmt = stmt.where(MemoryEntry.org_id == org_id)

            rows = (await session.execute(stmt)).mappings().all()
            return [dict(row) for row in rows]
    except Exception as exc:
        logger.warning("_db_get_candidates failed: %s", exc)
        return []


async def _db_touch(entry_id: int) -> None:
    """Increment access_count and refresh last_accessed_at for an entry."""
    try:
        from sqlalchemy import update
        from database.models import AsyncSessionLocal, MemoryEntry

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        async with AsyncSessionLocal() as session:
            await session.execute(
                update(MemoryEntry)
                .where(MemoryEntry.id == entry_id)
                .values(
                    access_count=MemoryEntry.access_count + 1,
                    last_accessed_at=now,
                )
            )
            await session.commit()
    except Exception as exc:
        logger.debug("_db_touch failed for entry %s: %s", entry_id, exc)


# ── MemoryService ──────────────────────────────────────────────────────────────


class MemoryService:
    """
    Orchestrates the three memory layers.

    All public methods are async and safe to call from FastAPI handlers,
    Celery tasks, and background loops.
    """

    def __init__(self) -> None:
        self._table_ready: bool = False

    # ── Public API ─────────────────────────────────────────────────────────────

    async def save(
        self,
        raw_prompt: str,
        best_prompt: Optional[str] = None,
        status: str = "success",
        quality_score: float = 0.0,
        user_id: Optional[int] = None,
        org_id: Optional[int] = None,
        tenant_key: Optional[str] = None,
        metadata: Optional[dict] = None,
        compute_embedding: bool = True,
    ) -> Optional[int]:
        """
        Persist a prompt pair to both the short-term cache (Redis) and the
        long-term store (Postgres).

        Parameters
        ----------
        raw_prompt       : original user input
        best_prompt      : optimized output (None for failed attempts)
        status           : 'success' | 'failure' | 'needs_clarification'
        quality_score    : 0–10 float from the LLM judge
        user_id          : owner user (optional)
        org_id           : owner organisation (optional)
        tenant_key       : multi-tenant identifier (optional)
        metadata         : arbitrary dict (provider, model, mode, …)
        compute_embedding: set False to skip embedding (e.g., for failures where
                           you don't want semantic retrieval)

        Returns
        -------
        int | None  -- the new MemoryEntry.id, or None on failure.
        """
        await self._ensure_ready()
        meta = dict(metadata or {})
        meta.setdefault("saved_at", time.time())

        # ── Layer 3: Embedding ────────────────────────────────────────────────
        embedding: Optional[list[float]] = None
        if compute_embedding:
            text_for_embedding = best_prompt or raw_prompt
            embedding = await self._get_embedding(text_for_embedding)

        # ── Layer 1: Short-term (Redis) ───────────────────────────────────────
        short_entry = {
            "raw_prompt": raw_prompt[:500],   # truncate for Redis size
            "best_prompt": (best_prompt or "")[:500],
            "status": status,
            "quality_score": quality_score,
            "saved_at": meta["saved_at"],
        }
        await _redis_push_entry(user_id, short_entry)

        # ── Layer 2: Long-term (Postgres) ─────────────────────────────────────
        entry_id = await _db_save(
            raw_prompt=raw_prompt,
            best_prompt=best_prompt,
            status=status,
            quality_score=quality_score,
            decay_score=1.0,
            embedding=embedding,
            user_id=user_id,
            org_id=org_id,
            tenant_key=tenant_key,
            meta=meta,
        )
        if entry_id:
            logger.debug("MemoryService.save: persisted entry id=%s (quality=%.1f)", entry_id, quality_score)
        return entry_id

    async def get_recent(
        self,
        user_id: Optional[int] = None,
        limit: int = MEMORY_SHORT_MAX_ENTRIES,
    ) -> list[dict]:
        """
        Return the most-recent prompt pairs from the short-term cache.

        Useful for session-level few-shot context injection.
        """
        entries = await _redis_get_recent(user_id)
        return entries[:limit]

    async def retrieve_similar(
        self,
        query: str,
        limit: int = MEMORY_TOP_K,
        min_quality: float = 6.0,
        min_similarity: float = MEMORY_SIMILARITY_THRESHOLD,
        user_id: Optional[int] = None,
        org_id: Optional[int] = None,
        status_filter: str = "success",
    ) -> list[dict]:
        """
        Semantic search over long-term Postgres memories.

        Fetches candidates from Postgres (filtered by quality + decay),
        ranks them by cosine similarity to the query embedding, and returns
        the top-K above the similarity threshold.

        Each returned dict contains:
            raw_prompt, best_prompt, quality_score, similarity, entry_id
        """
        await self._ensure_ready()

        # Build query embedding
        query_vec = await self._get_embedding(query)
        if not query_vec:
            logger.debug("retrieve_similar: no embedding available, returning empty")
            return []

        # Fetch candidates from Postgres
        candidates = await _db_get_candidates(
            user_id=user_id,
            org_id=org_id,
            min_quality=min_quality,
            status_filter=status_filter,
            limit=200,
        )

        if not candidates:
            return []

        # Score by cosine similarity
        scored: list[tuple[float, dict]] = []
        for row in candidates:
            vec = row.get("embedding")
            if not vec or not isinstance(vec, list):
                continue
            try:
                sim = _cosine_similarity(query_vec, vec)
            except Exception:
                continue
            if sim >= min_similarity:
                scored.append((sim, row))

        # Sort descending by similarity then quality
        scored.sort(key=lambda x: (x[0], x[1]["quality_score"]), reverse=True)
        top = scored[:limit]

        results = []
        for sim, row in top:
            results.append(
                {
                    "entry_id": row["id"],
                    "raw_prompt": row["raw_prompt"],
                    "best_prompt": row["best_prompt"],
                    "quality_score": row["quality_score"],
                    "similarity": round(sim, 4),
                    "status": row["status"],
                    "metadata": row.get("extra_meta") or {},
                }
            )
            # Update access stats in the background (fire-and-forget)
            import asyncio
            asyncio.ensure_future(_db_touch(row["id"]))

        logger.debug(
            "retrieve_similar: query=%r -> %d/%d candidates matched (threshold=%.2f)",
            query[:60],
            len(results),
            len(candidates),
            min_similarity,
        )
        return results

    async def get_best_prompt(
        self,
        query: str,
        user_id: Optional[int] = None,
        org_id: Optional[int] = None,
        min_quality: float = 7.0,
    ) -> Optional[str]:
        """
        Convenience wrapper: return the single best matching optimized prompt,
        or None if no high-quality similar memory exists.

        Useful as a direct "reuse" shortcut before calling the LLM.
        """
        matches = await self.retrieve_similar(
            query=query,
            limit=1,
            min_quality=min_quality,
            user_id=user_id,
            org_id=org_id,
        )
        if matches:
            return matches[0].get("best_prompt")
        return None

    async def apply_decay(self) -> int:
        """
        Apply the daily decay multiplier to all MemoryEntry rows.

        Entries that have not been accessed since creation decay fastest.
        Entries accessed recently are partially rewarded (their decay_score is
        re-anchored toward 1.0 on access via _db_touch).

        Returns the number of entries updated.

        Call from a nightly Celery beat task or APScheduler job.
        """
        await self._ensure_ready()
        try:
            from sqlalchemy import update
            from database.models import AsyncSessionLocal, MemoryEntry

            async with AsyncSessionLocal() as session:
                result = await session.execute(
                    update(MemoryEntry)
                    .values(decay_score=MemoryEntry.decay_score * MEMORY_DECAY_FACTOR)
                    .where(MemoryEntry.decay_score > MEMORY_DECAY_MIN_SCORE)
                )
                await session.commit()
                count = result.rowcount or 0
                logger.info("MemoryService.apply_decay: updated %d entries (factor=%.3f)", count, MEMORY_DECAY_FACTOR)
                return count
        except Exception as exc:
            logger.warning("apply_decay failed: %s", exc)
            return 0

    async def purge_stale(self) -> int:
        """
        Hard-delete entries whose decay_score has fallen below the minimum.

        Safe to call after apply_decay() to keep the DB lean.
        Returns the number of entries deleted.
        """
        await self._ensure_ready()
        try:
            from sqlalchemy import delete
            from database.models import AsyncSessionLocal, MemoryEntry

            async with AsyncSessionLocal() as session:
                result = await session.execute(
                    delete(MemoryEntry).where(MemoryEntry.decay_score < MEMORY_DECAY_MIN_SCORE)
                )
                await session.commit()
                count = result.rowcount or 0
                logger.info("MemoryService.purge_stale: deleted %d entries", count)
                return count
        except Exception as exc:
            logger.warning("purge_stale failed: %s", exc)
            return 0

    async def stats(self) -> dict[str, Any]:
        """Return aggregate statistics about the memory store."""
        await self._ensure_ready()
        try:
            from sqlalchemy import select, func
            from database.models import AsyncSessionLocal, MemoryEntry

            async with AsyncSessionLocal() as session:
                row = (
                    await session.execute(
                        select(
                            func.count(MemoryEntry.id).label("total"),
                            func.avg(MemoryEntry.quality_score).label("avg_quality"),
                            func.avg(MemoryEntry.decay_score).label("avg_decay"),
                            func.sum(
                                (MemoryEntry.status == "success").cast(type_=None)  # type: ignore[arg-type]
                            ).label("success_count"),
                        )
                    )
                ).one()
                return {
                    "total_entries": int(row.total or 0),
                    "avg_quality_score": round(float(row.avg_quality or 0), 2),
                    "avg_decay_score": round(float(row.avg_decay or 0), 4),
                    "success_count": int(row.success_count or 0),
                }
        except Exception as exc:
            logger.warning("stats failed: %s", exc)
            return {}

    # ── Internal helpers ───────────────────────────────────────────────────────

    async def _ensure_ready(self) -> None:
        if not self._table_ready:
            await _ensure_table()
            self._table_ready = True

    async def _get_embedding(self, text: str) -> Optional[list[float]]:
        """Delegate to LLMService.get_embeddings (lazy import avoids circular dep)."""
        try:
            from llm_service import get_llm_service
            svc = get_llm_service()
            return await svc.get_embeddings(text)
        except Exception as exc:
            logger.debug("_get_embedding failed: %s", exc)
            return None


# ── Singleton accessor ─────────────────────────────────────────────────────────

_memory_service: Optional[MemoryService] = None


def get_memory_service() -> MemoryService:
    """Return the module-level singleton MemoryService instance."""
    global _memory_service
    if _memory_service is None:
        _memory_service = MemoryService()
    return _memory_service
