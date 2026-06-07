"""
services/failure_store.py -- Self-Correction Loop (Failure Memory)
==================================================================

System 3: Closed-Loop Failure Avoidance

When a user submits negative feedback (thumbs-down), the failed prompt
is vectorized and stored in a "Failure Corpus."

During triage, new prompts are checked against this corpus.  If the
incoming prompt is semantically similar to a past failure (cosine ≥ 0.85),
the system forces a "gold_standard" execution path and attaches a warning.

Additionally tracks replay frequency per version to detect
over-compression and auto-relax compression targets.

Integration:
    - Called by TriageRouter during triage to check failure similarity
    - Fed by the /feedback endpoint when rating='down'
    - Compression relaxation consumed by PromptRefiner
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ── Config ─────────────────────────────────────────────────────────────────
FAILURE_SIMILARITY_THRESHOLD = float(os.getenv("FAILURE_SIMILARITY_THRESHOLD", "0.85"))
FAILURE_STORE_MAX_ENTRIES = int(os.getenv("FAILURE_STORE_MAX_ENTRIES", "500"))
REPLAY_COMPRESSION_THRESHOLD = int(os.getenv("REPLAY_COMPRESSION_THRESHOLD", "3"))  # replays before relaxation
COMPRESSION_RELAXATION_FACTOR = float(os.getenv("COMPRESSION_RELAXATION_FACTOR", "0.5"))  # reduce by 50%
FAILURE_REDIS_PREFIX = "failure_store:"
REPLAY_REDIS_PREFIX = "replay_count:"


@dataclass
class FailureMatch:
    """Returned when an incoming prompt matches a past failure."""
    matched: bool
    similarity: float = 0.0
    failed_prompt_snippet: str = ""
    failure_id: str = ""


@dataclass
class ReplayStats:
    """Replay frequency for a version, used for compression relaxation."""
    version_id: str
    replay_count: int = 0
    should_relax_compression: bool = False
    relaxation_factor: float = 1.0


class FailureStore:
    """
    In-memory + Redis-backed failure corpus with semantic similarity lookup.

    Uses the same embedding approach as memory_service.py Layer 3
    (cosine similarity over text embeddings), but restricted to failed prompts.
    """

    def __init__(self):
        self._local_failures: List[Dict[str, Any]] = []
        self._embedder = None

    def _get_embedder(self):
        """Lazy-load the embedding function from memory_service."""
        if self._embedder is None:
            try:
                from services.embedding_service import get_embedding
                self._embedder = get_embedding
            except ImportError:
                self._embedder = self._fallback_embed
        return self._embedder

    @staticmethod
    def _fallback_embed(text: str) -> List[float]:
        """Deterministic bag-of-words fallback when no embedding service is available."""
        import re, math
        words = re.findall(r"\b\w+\b", text.lower())
        vocab: Dict[str, int] = {}
        for w in words:
            h = hash(w) % 128
            vocab[h] = vocab.get(h, 0) + 1
        norm = math.sqrt(sum(v * v for v in vocab.values())) or 1.0
        return [vocab.get(i, 0) / norm for i in range(128)]

    @staticmethod
    def _cosine(a: List[float], b: List[float]) -> float:
        import math
        if len(a) != len(b) or not a:
            return 0.0
        dot = sum(x * y for x, y in zip(a, b))
        ma = math.sqrt(sum(x * x for x in a))
        mb = math.sqrt(sum(y * y for y in b))
        if ma == 0 or mb == 0:
            return 0.0
        return dot / (ma * mb)

    # ── Store a failure ────────────────────────────────────────────────────

    async def record_failure(
        self,
        raw_prompt: str,
        version_id: str = "",
        user_id: str = "",
        metadata: Optional[Dict] = None,
    ) -> None:
        """
        Vectorize and store a failed prompt.
        Called from the /feedback endpoint when rating='down'.
        """
        embed_fn = self._get_embedder()
        try:
            if asyncio.iscoroutinefunction(embed_fn):
                embedding = await embed_fn(raw_prompt)
            else:
                embedding = embed_fn(raw_prompt)
        except Exception as e:
            logger.warning("failure_store: embedding failed, using fallback: %s", e)
            embedding = self._fallback_embed(raw_prompt)

        entry = {
            "prompt_snippet": raw_prompt[:200],
            "embedding": embedding,
            "version_id": version_id,
            "user_id": user_id,
            "timestamp": time.time(),
            "metadata": metadata or {},
        }

        # Store locally
        self._local_failures.append(entry)
        if len(self._local_failures) > FAILURE_STORE_MAX_ENTRIES:
            self._local_failures = self._local_failures[-FAILURE_STORE_MAX_ENTRIES:]

        # Persist to Redis (fire-and-forget)
        try:
            await self._persist_to_redis(entry)
        except Exception as e:
            logger.debug("failure_store: Redis persist skipped: %s", e)

        logger.info(
            "failure_store: recorded failure version=%s corpus_size=%d",
            version_id[:12] if version_id else "?", len(self._local_failures),
        )

    # ── Check for similar failures ─────────────────────────────────────────

    async def check_similarity(self, raw_prompt: str) -> FailureMatch:
        """
        Check if an incoming prompt is semantically similar to any past failure.
        Returns FailureMatch with similarity score.
        """
        if not self._local_failures:
            return FailureMatch(matched=False)

        embed_fn = self._get_embedder()
        try:
            if asyncio.iscoroutinefunction(embed_fn):
                query_embed = await embed_fn(raw_prompt)
            else:
                query_embed = embed_fn(raw_prompt)
        except Exception:
            query_embed = self._fallback_embed(raw_prompt)

        best_sim = 0.0
        best_entry = None

        for entry in self._local_failures:
            sim = self._cosine(query_embed, entry["embedding"])
            if sim > best_sim:
                best_sim = sim
                best_entry = entry

        if best_sim >= FAILURE_SIMILARITY_THRESHOLD and best_entry:
            logger.warning(
                "failure_store: HIGH FAILURE PROBABILITY -- sim=%.3f threshold=%.3f",
                best_sim, FAILURE_SIMILARITY_THRESHOLD,
            )
            return FailureMatch(
                matched=True,
                similarity=round(best_sim, 4),
                failed_prompt_snippet=best_entry["prompt_snippet"],
                failure_id=best_entry.get("version_id", ""),
            )

        return FailureMatch(matched=False, similarity=round(best_sim, 4))

    # ── Replay tracking for compression relaxation ─────────────────────────

    async def record_replay(self, version_id: str) -> None:
        """Increment replay counter for a version."""
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            key = f"{REPLAY_REDIS_PREFIX}{version_id}"
            await wrapper.execute(
                lambda r: r.incr(key),
                fallback_value=None,
                label="failure_replay_incr",
            )
            await wrapper.execute(
                lambda r: r.expire(key, 86400 * 30),  # 30 day TTL
                label="failure_replay_ttl",
            )
        except Exception as e:
            logger.debug("failure_store: replay tracking skipped: %s", e)

    async def get_replay_stats(self, version_id: str) -> ReplayStats:
        """Check if a version has been replayed enough to trigger compression relaxation."""
        count = 0
        try:
            from services.redis_client_wrapper import get_redis_wrapper
            wrapper = get_redis_wrapper()
            key = f"{REPLAY_REDIS_PREFIX}{version_id}"
            raw = await wrapper.execute(
                lambda r: r.get(key),
                fallback_value=None,
                label="failure_replay_get",
            )
            if raw:
                count = int(raw)
        except Exception:
            pass

        should_relax = count >= REPLAY_COMPRESSION_THRESHOLD
        factor = COMPRESSION_RELAXATION_FACTOR if should_relax else 1.0

        return ReplayStats(
            version_id=version_id,
            replay_count=count,
            should_relax_compression=should_relax,
            relaxation_factor=factor,
        )

    # ── Redis persistence ──────────────────────────────────────────────────

    async def _persist_to_redis(self, entry: Dict) -> None:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        key = f"{FAILURE_REDIS_PREFIX}{int(entry['timestamp'] * 1000)}"
        payload = json.dumps({
            "prompt_snippet": entry["prompt_snippet"],
            "version_id": entry.get("version_id", ""),
            "user_id": entry.get("user_id", ""),
            "timestamp": entry["timestamp"],
        })
        await wrapper.execute(
            lambda r: r.setex(key, 86400 * 30, payload),  # 30 day TTL
            label="failure_store_persist",
        )

    # ── Stats ──────────────────────────────────────────────────────────────

    def stats(self) -> Dict:
        return {
            "corpus_size": len(self._local_failures),
            "max_entries": FAILURE_STORE_MAX_ENTRIES,
            "similarity_threshold": FAILURE_SIMILARITY_THRESHOLD,
        }


# ── Singleton ──────────────────────────────────────────────────────────────
_store: Optional[FailureStore] = None

def get_failure_store() -> FailureStore:
    global _store
    if _store is None:
        _store = FailureStore()
    return _store
