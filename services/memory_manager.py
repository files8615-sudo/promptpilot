"""
Memory Manager — Phase 1 (Omni-Channel Architecture)

Provides a unified, cross-client memory layer that powers:
  - Semantic Cache: vector-similarity lookup before hitting any LLM API
  - Short-Term (Redis): last N turns per user session, TTL-based
  - Long-Term (Vector DB): persistent embeddings for workspace knowledge

All three stores are accessed through a single MemoryManager facade so
any client (VS Code, Browser Extension, Web) shares the same memory state.

Architecture:
  ┌─────────────────────────────────────────────────────────────────┐
  │ L1 — Exact Cache (Redis hash, TTL 5 min)                        │
  │   - Key: SHA-256(normalized_prompt)                             │
  │   - Hit rate target: 15–20% of all requests                    │
  ├─────────────────────────────────────────────────────────────────┤
  │ L2 — Semantic Cache (pgvector cosine similarity, threshold 0.92)│
  │   - Embedding: text-embedding-3-small (1536-dim) via OpenAI     │
  │   - Hit rate target: 25–35% of cache-missed requests            │
  ├─────────────────────────────────────────────────────────────────┤
  │ L3 — Conversation Context (Redis list, last 20 turns, TTL 1 hr) │
  │   - Provides rolling conversation window to routing engine      │
  ├─────────────────────────────────────────────────────────────────┤
  │ L4 — Long-Term Workspace Memory (pgvector, no TTL)              │
  │   - Code snippets, architecture notes indexed from VS Code      │
  │   - Shared across team for Pro+ orgs                           │
  └─────────────────────────────────────────────────────────────────┘
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ── Configuration ─────────────────────────────────────────────────────────────
SEMANTIC_SIMILARITY_THRESHOLD = float(os.getenv("MEMORY_SEMANTIC_THRESHOLD", "0.92"))
EXACT_CACHE_TTL_SEC            = int(os.getenv("MEMORY_EXACT_TTL_SEC",       "300"))   # 5 min
CONVERSATION_TTL_SEC           = int(os.getenv("MEMORY_CONVO_TTL_SEC",       "3600"))  # 1 hr
MAX_CONVERSATION_TURNS         = int(os.getenv("MEMORY_MAX_TURNS",           "20"))


# ── Data models ───────────────────────────────────────────────────────────────

@dataclass
class CacheEntry:
    query:        str
    response:     str
    model_used:   str
    tokens_saved: int
    source_client: str
    created_at:   float = field(default_factory=time.time)
    hit_count:    int   = 0


@dataclass
class MemoryLookupResult:
    hit:           bool
    layer:         str        # "exact" | "semantic" | "miss"
    entry:         Optional[CacheEntry] = None
    similarity:    float = 0.0
    tokens_saved:  int   = 0
    latency_ms:    float = 0.0


@dataclass
class ConversationTurn:
    role:    str   # "user" | "assistant"
    content: str
    ts:      float = field(default_factory=time.time)


# ── Memory Manager ────────────────────────────────────────────────────────────

class MemoryManager:
    """
    Unified cross-client memory facade.

    All methods are async-compatible (they defer I/O) but ship sync stubs
    that degrade gracefully when Redis / pgvector are unavailable. This
    ensures the API never crashes due to a missing cache backend.

    Usage::

        from services.memory_manager import get_memory_manager
        mm = get_memory_manager()

        # Before routing — check cache
        result = mm.lookup(query="Explain auth bug", user_id="u1", org_id="org1")
        if result.hit:
            return result.entry.response   # free answer, $0 LLM cost

        # After routing + LLM call — store result
        mm.store(query=..., response=..., model_used=..., user_id=..., org_id=...)
    """

    def lookup(
        self,
        query:      str,
        user_id:    str,
        org_id:     Optional[str] = None,
        plan_code:  str = "free",
    ) -> MemoryLookupResult:
        """
        L1 → L2 cache lookup.
        Returns MemoryLookupResult with hit=True if a cached answer exists.
        """
        t0 = time.monotonic()

        # ── L1: Exact cache ───────────────────────────────────────────────────
        exact = self._exact_lookup(query, user_id, org_id)
        if exact:
            latency = (time.monotonic() - t0) * 1000
            logger.info("memory L1 hit user=%s latency=%.1fms", user_id, latency)
            return MemoryLookupResult(
                hit=True, layer="exact", entry=exact,
                tokens_saved=exact.tokens_saved, latency_ms=latency,
            )

        # ── L2: Semantic cache ────────────────────────────────────────────────
        if self._semantic_cache_available():
            semantic, similarity = self._semantic_lookup(query, user_id, org_id)
            if semantic and similarity >= SEMANTIC_SIMILARITY_THRESHOLD:
                latency = (time.monotonic() - t0) * 1000
                logger.info(
                    "memory L2 hit user=%s similarity=%.3f latency=%.1fms",
                    user_id, similarity, latency,
                )
                return MemoryLookupResult(
                    hit=True, layer="semantic", entry=semantic,
                    similarity=similarity, tokens_saved=semantic.tokens_saved,
                    latency_ms=latency,
                )

        latency = (time.monotonic() - t0) * 1000
        logger.debug("memory miss user=%s latency=%.1fms", user_id, latency)
        return MemoryLookupResult(hit=False, layer="miss", latency_ms=latency)

    def store(
        self,
        query:        str,
        response:     str,
        model_used:   str,
        user_id:      str,
        org_id:       Optional[str] = None,
        tokens_used:  int = 0,
        source_client: str = "unknown",
    ) -> None:
        """
        Persist an LLM response to L1 (always) and L2 (if available).
        Tokens saved is estimated as the full token count of the response
        (future hits will avoid re-generating it).
        """
        entry = CacheEntry(
            query=query,
            response=response,
            model_used=model_used,
            tokens_saved=tokens_used,
            source_client=source_client,
        )
        self._exact_store(entry, user_id, org_id)
        if self._semantic_cache_available():
            self._semantic_store(entry, user_id, org_id)

    def get_conversation_context(
        self,
        user_id:  str,
        org_id:   Optional[str] = None,
        max_turns: int = MAX_CONVERSATION_TURNS,
    ) -> List[ConversationTurn]:
        """Retrieve the recent conversation window for context injection."""
        try:
            redis = self._get_redis()
            if redis is None:
                return []
            key  = self._convo_key(user_id, org_id)
            raw  = redis.lrange(key, -max_turns * 2, -1)
            turns = []
            for item in raw:
                try:
                    d = json.loads(item)
                    turns.append(ConversationTurn(**d))
                except Exception:
                    pass
            return turns
        except Exception as exc:
            logger.warning("memory get_conversation_context failed: %s", exc)
            return []

    def append_conversation_turn(
        self,
        role:    str,
        content: str,
        user_id: str,
        org_id:  Optional[str] = None,
    ) -> None:
        """Append a single turn to the rolling conversation window."""
        try:
            redis = self._get_redis()
            if redis is None:
                return
            key  = self._convo_key(user_id, org_id)
            turn = ConversationTurn(role=role, content=content)
            redis.rpush(key, json.dumps({
                "role": turn.role,
                "content": turn.content,
                "ts": turn.ts,
            }))
            # Keep only the last MAX_CONVERSATION_TURNS * 2 entries
            redis.ltrim(key, -(MAX_CONVERSATION_TURNS * 2), -1)
            redis.expire(key, CONVERSATION_TTL_SEC)
        except Exception as exc:
            logger.warning("memory append_conversation_turn failed: %s", exc)

    def index_workspace_fragment(
        self,
        content:   str,
        file_path: str,
        user_id:   str,
        org_id:    Optional[str] = None,
        metadata:  Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        Store a code/text fragment from a VS Code workspace into Long-Term memory.
        This allows the semantic cache to answer cross-session questions.
        Returns True if indexed successfully.
        """
        if not self._semantic_cache_available():
            return False
        try:
            self._vector_upsert(
                content=content,
                metadata={
                    "file_path": file_path,
                    "user_id":   user_id,
                    "org_id":    org_id or "",
                    **(metadata or {}),
                },
            )
            logger.debug("memory indexed workspace fragment file=%s user=%s", file_path, user_id)
            return True
        except Exception as exc:
            logger.warning("memory index_workspace_fragment failed: %s", exc)
            return False

    def get_cache_stats(self, user_id: str, org_id: Optional[str] = None) -> Dict[str, Any]:
        """Return cache hit statistics for the ROI savings dashboard."""
        try:
            redis = self._get_redis()
            if redis is None:
                return {"available": False}
            key = f"memory:stats:{org_id or user_id}"
            raw = redis.hgetall(key)
            return {
                "available":      True,
                "l1_hits":        int(raw.get(b"l1_hits", 0)),
                "l2_hits":        int(raw.get(b"l2_hits", 0)),
                "total_lookups":  int(raw.get(b"total_lookups", 0)),
                "tokens_saved":   int(raw.get(b"tokens_saved", 0)),
            }
        except Exception as exc:
            logger.warning("memory get_cache_stats failed: %s", exc)
            return {"available": False, "error": str(exc)}

    # ── Internal helpers ──────────────────────────────────────────────────────

    @staticmethod
    def _normalize_query(query: str) -> str:
        """Lowercase + collapse whitespace for consistent cache keys."""
        return " ".join(query.lower().split())

    @staticmethod
    def _exact_key(query: str, user_id: str, org_id: Optional[str]) -> str:
        scope = org_id or user_id
        digest = hashlib.sha256(f"{scope}:{query}".encode()).hexdigest()
        return f"memory:exact:{digest}"

    @staticmethod
    def _convo_key(user_id: str, org_id: Optional[str]) -> str:
        scope = org_id or user_id
        return f"memory:convo:{scope}"

    def _exact_lookup(
        self, query: str, user_id: str, org_id: Optional[str]
    ) -> Optional[CacheEntry]:
        try:
            redis = self._get_redis()
            if redis is None:
                return None
            key = self._exact_key(self._normalize_query(query), user_id, org_id)
            raw = redis.get(key)
            if raw:
                d = json.loads(raw)
                # Increment hit counter for stats
                stats_key = f"memory:stats:{org_id or user_id}"
                redis.hincrby(stats_key, "l1_hits", 1)
                redis.hincrby(stats_key, "total_lookups", 1)
                redis.hincrby(stats_key, "tokens_saved", d.get("tokens_saved", 0))
                return CacheEntry(**d)
        except Exception as exc:
            logger.warning("memory _exact_lookup failed: %s", exc)
        return None

    def _exact_store(
        self, entry: CacheEntry, user_id: str, org_id: Optional[str]
    ) -> None:
        try:
            redis = self._get_redis()
            if redis is None:
                return
            key = self._exact_key(self._normalize_query(entry.query), user_id, org_id)
            redis.setex(key, EXACT_CACHE_TTL_SEC, json.dumps({
                "query":        entry.query,
                "response":     entry.response,
                "model_used":   entry.model_used,
                "tokens_saved": entry.tokens_saved,
                "source_client": entry.source_client,
                "created_at":   entry.created_at,
                "hit_count":    entry.hit_count,
            }))
        except Exception as exc:
            logger.warning("memory _exact_store failed: %s", exc)

    def _semantic_lookup(
        self, query: str, user_id: str, org_id: Optional[str]
    ) -> tuple[Optional[CacheEntry], float]:
        """
        Performs a cosine-similarity search against the pgvector store.
        Returns (entry, similarity_score) or (None, 0.0) on miss/error.
        """
        try:
            from services.vector_store import get_vector_store
            vs = get_vector_store()
            results = vs.similarity_search(
                query=query,
                namespace=org_id or user_id,
                top_k=1,
                score_threshold=SEMANTIC_SIMILARITY_THRESHOLD,
            )
            if results:
                top = results[0]
                entry = CacheEntry(
                    query=top.get("query", query),
                    response=top.get("response", ""),
                    model_used=top.get("model_used", "unknown"),
                    tokens_saved=top.get("tokens_saved", 0),
                    source_client=top.get("source_client", "unknown"),
                )
                # Increment stats
                redis = self._get_redis()
                if redis:
                    stats_key = f"memory:stats:{org_id or user_id}"
                    redis.hincrby(stats_key, "l2_hits", 1)
                    redis.hincrby(stats_key, "total_lookups", 1)
                    redis.hincrby(stats_key, "tokens_saved", entry.tokens_saved)
                return entry, top.get("score", 0.0)
        except ImportError:
            pass  # vector store not yet wired — degrade gracefully
        except Exception as exc:
            logger.warning("memory _semantic_lookup failed: %s", exc)
        return None, 0.0

    def _semantic_store(
        self, entry: CacheEntry, user_id: str, org_id: Optional[str]
    ) -> None:
        try:
            from services.vector_store import get_vector_store
            get_vector_store().upsert(
                text=entry.query,
                metadata={
                    "response":     entry.response,
                    "model_used":   entry.model_used,
                    "tokens_saved": entry.tokens_saved,
                    "source_client": entry.source_client,
                    "user_id":      user_id,
                    "org_id":       org_id or "",
                },
                namespace=org_id or user_id,
            )
        except ImportError:
            pass
        except Exception as exc:
            logger.warning("memory _semantic_store failed: %s", exc)

    def _vector_upsert(self, content: str, metadata: Dict[str, Any]) -> None:
        from services.vector_store import get_vector_store
        get_vector_store().upsert(text=content, metadata=metadata,
                                  namespace=metadata.get("org_id") or metadata.get("user_id", ""))

    @staticmethod
    def _semantic_cache_available() -> bool:
        try:
            from services.vector_store import get_vector_store   # noqa: F401
            return True
        except ImportError:
            return False

    @staticmethod
    def _get_redis():
        try:
            from services.cache import get_redis_client
            return get_redis_client()
        except Exception:
            return None


# ── Singleton accessor ────────────────────────────────────────────────────────

_manager: Optional[MemoryManager] = None


def get_memory_manager() -> MemoryManager:
    global _manager
    if _manager is None:
        _manager = MemoryManager()
    return _manager
