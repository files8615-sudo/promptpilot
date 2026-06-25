"""
Semantic Cache -- v2.5.0: Hybrid Embedding + Prefilter + Intent Matching

Problem:
    Hash-based cache (PromptCacheService) only matches exact prompts.
    Two semantically identical prompts with different wording produce
    different hashes -> cache miss -> wasted LLM call + cost.

v2.5.0 Upgrades:
    1. HybridEmbedder: sentence-transformers (all-MiniLM-L6-v2) with
       fallback to local n-gram fingerprinting (zero dependency).
    2. Cheap prefilter: token overlap + hash similarity BEFORE embedding.
    3. numpy-vectorized batch cosine similarity for O(N) scan.
    4. Dynamic thresholds: code/compliance -> 0.99, general -> 0.92.
    5. Intent matching: task_type + output_format must align.
    6. Cached embeddings in Redis to avoid re-computation.

Storage:
    Redis sorted set + hash for each mode:
        sem_cache:idx:{scope}:{mode}     -> ZSET (score=timestamp, member=cache_id)
        sem_cache:vec:{scope}:{cache_id} -> JSON { embedding, response, prompt_hash, ts, meta }
        sem_cache:emb:{hash}             -> cached embedding vector (TTL 7d)

    Max entries per mode: 2000 (LRU eviction via ZREMRANGEBYRANK).

Search:
    Step 1: cheap prefilter (token Jaccard + length ratio) -> skip candidates < 0.60
    Step 2: numpy batch cosine on survivors -> top match above dynamic threshold
    Step 3: intent match gate -> task_type + output_format alignment

    For 2000 vectors × 384 dims with numpy: < 5ms.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ── Cache encryption (AES-256 via Fernet) ─────────────────────
# Set SEM_CACHE_ENCRYPTION_KEY to a valid Fernet key to encrypt stored payloads.
# Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
_CACHE_ENCRYPTION_KEY = os.getenv("SEM_CACHE_ENCRYPTION_KEY", "")
_fernet = None
if _CACHE_ENCRYPTION_KEY:
    try:
        from cryptography.fernet import Fernet as _Fernet
        _fernet = _Fernet(_CACHE_ENCRYPTION_KEY.encode())
        logger.info("SemanticCache: payload encryption enabled")
    except Exception as _enc_err:
        logger.warning("SemanticCache: encryption key invalid, cache encryption DISABLED: %s", _enc_err)


def _encrypt_payload(data: str) -> str:
    """Encrypt cache payload string if a Fernet key is configured."""
    if _fernet is None:
        return data
    return _fernet.encrypt(data.encode()).decode()


def _decrypt_payload(data: str) -> str:
    """Decrypt cache payload string if a Fernet key is configured."""
    if _fernet is None:
        return data
    try:
        return _fernet.decrypt(data.encode()).decode()
    except Exception:
        # If decryption fails (e.g. key rotation), treat as miss
        return ""

# ── Configuration ──────────────────────────────────────────────
SIMILARITY_THRESHOLD = float(os.getenv("SEM_CACHE_SIMILARITY", "0.92"))
MAX_ENTRIES_PER_MODE = int(os.getenv("SEM_CACHE_MAX_ENTRIES", "2000"))
SEARCH_TOP_N = int(os.getenv("SEM_CACHE_SEARCH_N", "200"))
CACHE_TTL_SECONDS = int(os.getenv("SEM_CACHE_TTL", "86400"))  # 24h
ENABLE_SEMANTIC_CACHE = os.getenv("ENABLE_SEMANTIC_CACHE", "0").strip().lower() in {
    "1", "true", "yes", "on",
}
MAX_LENGTH_RATIO = float(os.getenv("SEM_CACHE_MAX_LENGTH_RATIO", "1.15"))
# v2.2.0: Cache Aging -- stale entry re-validation
CACHE_MAX_AGE_DAYS = int(os.getenv("SEM_CACHE_MAX_AGE_DAYS", "30"))
STALE_SIMILARITY_THRESHOLD = float(os.getenv("SEM_CACHE_STALE_SIMILARITY", "0.98"))
# v2.5.0: Prefilter threshold
PREFILTER_JACCARD_MIN = float(os.getenv("SEM_CACHE_PREFILTER_JACCARD", "0.60"))
# v2.5.0: Embedding cache TTL (7 days)
EMBEDDING_CACHE_TTL = int(os.getenv("SEM_CACHE_EMBEDDING_TTL", "604800"))
# AI-COST-4: TTL jitter range (default ±10%).  Prevents thundering-herd expiration.
CACHE_TTL_JITTER_PCT = float(os.getenv("SEM_CACHE_TTL_JITTER_PCT", "0.10"))
# AI-COST-3: Secret for HMAC-signing cache key tenant scope.
# MUST be set in production. If unset, cache reads/writes are disabled (fail-closed).
# Generate with: python -c "import secrets; print(secrets.token_hex(32))"
_CACHE_HMAC_SECRET_RAW = os.getenv("SEM_CACHE_HMAC_SECRET", "")
if not _CACHE_HMAC_SECRET_RAW:
    logger.critical(
        "SEM_CACHE_HMAC_SECRET is not set. Semantic cache tenant isolation is DISABLED (fail-closed). "
        "Set this env var to a 32-byte random hex string before deploying."
    )
    ENABLE_SEMANTIC_CACHE = False
    _CACHE_HMAC_SECRET = None
else:
    _CACHE_HMAC_SECRET = _CACHE_HMAC_SECRET_RAW.encode()

import hmac as _hmac
import secrets as _secrets


def _jittered_ttl(base_ttl: int) -> int:
    """AI-COST-4 FIX: Add ±CACHE_TTL_JITTER_PCT random jitter to TTL.

    Without jitter, entries stored during a bulk warm-up all expire at the
    same second, causing a thundering herd that simultaneously misses to the
    LLM and blows the monthly AI budget.
    """
    jitter = int(base_ttl * CACHE_TTL_JITTER_PCT)
    return base_ttl + _secrets.randbelow(2 * jitter + 1) - jitter


def _signed_tenant_scope(org_id: int | None, user_id: int | None = None) -> str:
    """AI-COST-3 FIX: Return an HMAC-signed cache namespace for (org_id, user_id).

    The old code used a plain "org:ORG_ID" prefix, which means any request that
    could guess or enumerate org_id values could potentially read another
    organisation's cached responses. The HMAC makes the namespace unpredictable.
    """
    if _CACHE_HMAC_SECRET is None:
        raise ValueError(
            "Cache HMAC secret not configured — semantic cache disabled (fail-closed). "
            "Set SEM_CACHE_HMAC_SECRET environment variable."
        )
    raw = f"org:{org_id or 'global'}:user:{user_id or 'anon'}"
    mac = _hmac.new(_CACHE_HMAC_SECRET, raw.encode(), "sha256").hexdigest()[:24]
    return mac

# ── Dynamic thresholds per task type ──────────────────────────
_DOMAIN_THRESHOLDS: dict[str, float] = {
    "code": 0.99,
    "compliance": 0.99,
    "medical": 0.99,
    "legal": 0.98,
    "general": 0.92,
    "creative": 0.90,
    "marketing": 0.91,
}


def _get_dynamic_threshold(task_type: str, base_threshold: float) -> float:
    """Return domain-specific similarity threshold, at least as strict as base."""
    domain_th = _DOMAIN_THRESHOLDS.get(task_type, base_threshold)
    return max(domain_th, base_threshold)


# ── Numpy availability ────────────────────────────────────────
_numpy_available = False
try:
    import numpy as np
    _numpy_available = True
except ImportError:
    np = None  # type: ignore


# ── Sentence-Transformers availability (lazy-loaded) ──────────
# The model is NOT loaded at import time to avoid blocking server startup.
# It is loaded on the first call to _get_st_model().
_st_model = None
_st_available = False
_st_load_attempted = False
_ST_MODEL_NAME = os.getenv("SEM_CACHE_EMBEDDING_MODEL", "all-MiniLM-L6-v2")
# P8-1 FIX: Pin model revision to prevent silent embedding dimension changes on HuggingFace Hub updates.
# Generate the revision hash by running:
#   python -c "from sentence_transformers import SentenceTransformer; m = SentenceTransformer('all-MiniLM-L6-v2'); print(m._model_card_vars)"
# Or set to a specific git commit SHA from https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2
_ST_MODEL_REVISION = os.getenv("SEM_CACHE_EMBEDDING_REVISION", None)  # None = latest (not recommended for prod)
_ST_EMBEDDING_DIM = 384  # all-MiniLM-L6-v2 dimension


def _get_st_model():
    """Lazily load sentence-transformers model on first use."""
    global _st_model, _st_available, _st_load_attempted, _ST_EMBEDDING_DIM
    if _st_load_attempted:
        return _st_model
    _st_load_attempted = True

    # P8-1 FIX: Warn operators when model revision is not pinned.
    if _ST_MODEL_REVISION is None:
        logger.warning(
            "SemanticCache: SEM_CACHE_EMBEDDING_REVISION is not set. "
            "Using latest model version from HuggingFace Hub — a hub update could silently "
            "change embedding dimensions and invalidate all stored cache vectors. "
            "Pin the revision by setting SEM_CACHE_EMBEDDING_REVISION=<commit-sha>. "
            "For production, pre-bake the model into the container image to avoid "
            "60-120s cold starts and readiness probe failures in restricted egress environments."
        )

    try:
        from sentence_transformers import SentenceTransformer
        _st_model = SentenceTransformer(_ST_MODEL_NAME, revision=_ST_MODEL_REVISION)
        _st_available = True
        _ST_EMBEDDING_DIM = _st_model.get_sentence_embedding_dimension()
        logger.info("SemanticCache: sentence-transformers loaded model=%s revision=%s dim=%d",
                    _ST_MODEL_NAME, _ST_MODEL_REVISION or "latest", _ST_EMBEDDING_DIM)
    except Exception as _st_err:
        logger.info("SemanticCache: sentence-transformers unavailable (%s), using local n-gram embedder", _st_err)
        _st_model = None
        _st_available = False
    return _st_model


# Effective embedding dimension (default; updated after lazy load)
EMBEDDING_DIM = _ST_EMBEDDING_DIM if _st_available else int(os.getenv("SEM_CACHE_EMBEDDING_DIM", "128"))


# ── Embedder classes ──────────────────────────────────────────

class LocalEmbedder:
    """
    Lightweight local embedding using character n-gram hashing.

    Creates a 128-dimensional vector from character 3/4/5-grams.
    No external API, no model download, <1ms per prompt.

    Accuracy: good enough for near-duplicate detection (>0.92 threshold).
    Not suitable for true semantic similarity (e.g. "car" ≈ "automobile").
    For production semantic matching, use HybridEmbedder instead.
    """

    def __init__(self, dim: int = 128, ngram_range: tuple = (3, 5)):
        self.dim = dim
        self.ngram_range = ngram_range

    def embed(self, text: str) -> List[float]:
        """Generate a normalized embedding vector for the given text."""
        if not text:
            return [0.0] * self.dim

        # Normalize text
        text = re.sub(r"\s+", " ", text.lower().strip())

        # Generate character n-grams and hash into buckets
        vector = [0.0] * self.dim
        total_grams = 0

        for n in range(self.ngram_range[0], self.ngram_range[1] + 1):
            for i in range(len(text) - n + 1):
                gram = text[i:i + n]
                # Hash gram to a bucket index
                h = int(hashlib.sha256(gram.encode()).hexdigest()[:16], 16)
                bucket = h % self.dim
                # Sign hash for better distribution (simhash-style)
                sign = 1 if (h >> 16) % 2 == 0 else -1
                vector[bucket] += sign
                total_grams += 1

        # L2 normalize
        norm = math.sqrt(sum(v * v for v in vector))
        if norm > 0:
            vector = [v / norm for v in vector]

        return vector

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        return [self.embed(t) for t in texts]


class HybridEmbedder:
    """
    v2.5.0 -- Production embedder with sentence-transformers + local fallback.

    Uses all-MiniLM-L6-v2 (384-dim) when available for true semantic similarity.
    Falls back to LocalEmbedder (128-dim n-gram hashing) when unavailable.
    Caches embeddings in Redis to avoid recomputation (TTL 7d).
    """

    def __init__(self):
        self._local = LocalEmbedder(dim=128)
        self._embedding_pool: dict[str, List[float]] = {}

    @property
    def dim(self) -> int:
        model = self._st_model()
        if model is not None:
            return _ST_EMBEDDING_DIM
        return 128

    def _st_model(self):
        """Return the lazily-loaded sentence-transformers model (or None)."""
        return _get_st_model()

    def embed(self, text: str) -> List[float]:
        """Generate embedding -- sentence-transformers if available, else local."""
        if not text:
            return [0.0] * self.dim

        model = self._st_model()
        if model is not None:
            try:
                vec = model.encode(text, normalize_embeddings=True)
                return vec.tolist() if hasattr(vec, 'tolist') else list(vec)
            except Exception:
                pass  # fall through to local

        return self._local.embed(text)

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        """Batch embed -- uses native batching for sentence-transformers."""
        if not texts:
            return []

        model = self._st_model()
        if model is not None:
            try:
                vecs = model.encode(texts, normalize_embeddings=True, batch_size=32)
                return [v.tolist() if hasattr(v, 'tolist') else list(v) for v in vecs]
            except Exception:
                pass  # fall through

        return [self._local.embed(t) for t in texts]

    async def embed_cached(self, text: str, prompt_hash: str) -> List[float]:
        """
        Embed with in-memory LRU and Redis caching -- avoids re-embedding identical prompts.
        Uses prompt_hash as the cache key.
        """
        # 1. Local in-memory LRU check
        if prompt_hash in self._embedding_pool:
            vec = self._embedding_pool.pop(prompt_hash)
            self._embedding_pool[prompt_hash] = vec  # move to end (MRU)
            return vec

        # 2. Redis cache check
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if wrapper.health.is_available:
            cache_key = f"sem_cache:emb:{prompt_hash}"
            try:
                raw = await wrapper.execute(
                    lambda r: r.get(cache_key),
                    fallback_value=None,
                    timeout=0.1,
                    label="emb_cache_get",
                )
                if raw:
                    vec = json.loads(raw)
                    # Store in local LRU pool
                    self._embedding_pool[prompt_hash] = vec
                    if len(self._embedding_pool) > 200:
                        oldest_key = next(iter(self._embedding_pool))
                        self._embedding_pool.pop(oldest_key, None)
                    return vec
            except Exception:
                pass

        # 3. Compute fresh embedding
        vec = self.embed(text)

        # 4. Store in local LRU pool
        self._embedding_pool[prompt_hash] = vec
        if len(self._embedding_pool) > 200:
            oldest_key = next(iter(self._embedding_pool))
            self._embedding_pool.pop(oldest_key, None)

        # 5. Store in Redis
        if wrapper.health.is_available:
            try:
                await wrapper.execute(
                    lambda r: r.setex(
                        f"sem_cache:emb:{prompt_hash}",
                        EMBEDDING_CACHE_TTL,
                        json.dumps(vec, separators=(",", ":")),
                    ),
                    timeout=0.1,
                    label="emb_cache_set",
                )
            except Exception:
                pass

        return vec


# ── Similarity functions ──────────────────────────────────────

def cosine_similarity(a: List[float], b: List[float]) -> float:
    """Compute cosine similarity between two vectors."""
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def batch_cosine_similarity(query_vec: List[float], matrix: List[List[float]]) -> List[float]:
    """
    Compute cosine similarity between query_vec and each row in matrix.
    Uses numpy when available (~50x faster for 2000×384 matrices).
    Falls back to pure Python otherwise.
    """
    if not matrix:
        return []
    if _numpy_available and np is not None:
        q = np.array(query_vec, dtype=np.float32)
        m = np.array(matrix, dtype=np.float32)
        # Batch dot product
        dots = m @ q
        # Norms
        q_norm = np.linalg.norm(q)
        m_norms = np.linalg.norm(m, axis=1)
        # Avoid division by zero
        denom = q_norm * m_norms
        denom = np.where(denom == 0, 1.0, denom)
        sims = dots / denom
        return sims.tolist()
    else:
        return [cosine_similarity(query_vec, row) for row in matrix]


# ── Prefilter helpers ─────────────────────────────────────────

def _normalized_terms(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]{2,}", (text or "").lower()))


def _extract_numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text or ""))


def _token_jaccard(a: str, b: str) -> float:
    """Fast token-level Jaccard for prefilter (no embedding needed)."""
    set_a = _normalized_terms(a)
    set_b = _normalized_terms(b)
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / max(1, len(set_a | set_b))


def _intent_match(query_meta: dict, candidate_meta: dict) -> bool:
    """
    v2.5.0 -- Intent alignment gate.
    Task type and output format must match for a cache hit to be valid.
    """
    q_task = str(query_meta.get("task_type", "")).lower()
    c_task = str(candidate_meta.get("task_type", "")).lower()
    q_fmt = str(query_meta.get("output_format", "")).lower()
    c_fmt = str(candidate_meta.get("output_format", "")).lower()

    # Task type must match exactly
    if q_task and c_task and q_task != c_task:
        return False

    # Output format must match (or be unspecified on either side)
    if q_fmt and c_fmt and q_fmt != c_fmt:
        return False

    return True


# ── SemanticCache ─────────────────────────────────────────────

class SemanticCache:
    """
    v2.5.0 -- Hybrid semantic cache with prefilter + intent matching.

    Lookup flow:
        1. Cheap prefilter (token Jaccard ≥ 0.60) eliminates distant candidates
        2. Embedding similarity (numpy-vectorized) on survivors
        3. Intent match gate (task_type + output_format alignment)
        4. Dynamic threshold per domain (code=0.99, general=0.92)

    Returns:
        {
            "cache_hit": true/false,
            "similarity": float,
            "intent_match": true/false,
            "response": ...,
            ...
        }
    """

    def __init__(self, embedder: Optional[HybridEmbedder] = None):
        self._embedder = embedder or HybridEmbedder()

    @staticmethod
    def _tenant_scope(org_id: int | None) -> str:
        """P5-1 FIX: Return HMAC-signed tenant namespace to prevent cross-tenant key enumeration.

        Previously used plain f'org:{org_id}' which allowed predictable Redis key enumeration.
        Now delegates to _signed_tenant_scope() which HMAC-signs the namespace.

        Raises ValueError if org_id is missing OR if SEM_CACHE_HMAC_SECRET is not configured
        (fail-closed: better to miss cache than leak cross-tenant data).
        """
        if org_id is None:
            raise ValueError("org_id is required for semantic cache operations")
        if not _CACHE_HMAC_SECRET:
            raise ValueError(
                "SEM_CACHE_HMAC_SECRET is not configured — semantic cache disabled (fail-closed). "
                "Set this env var to enable the cache."
            )
        return _signed_tenant_scope(org_id=org_id)

    def _is_near_duplicate(self, query: str, candidate: str, similarity: float) -> bool:
        if similarity < SIMILARITY_THRESHOLD:
            return False

        query_norm = re.sub(r"\s+", " ", (query or "").strip().lower())
        candidate_norm = re.sub(r"\s+", " ", (candidate or "").strip().lower())
        if not query_norm or not candidate_norm:
            return False

        q_len = len(query_norm)
        c_len = len(candidate_norm)
        if min(q_len, c_len) == 0:
            return False
        length_ratio = max(q_len, c_len) / min(q_len, c_len)
        if length_ratio > MAX_LENGTH_RATIO:
            return False

        query_numbers = _extract_numbers(query_norm)
        candidate_numbers = _extract_numbers(candidate_norm)
        if query_numbers != candidate_numbers:
            return False

        query_terms = _normalized_terms(query_norm)
        candidate_terms = _normalized_terms(candidate_norm)
        if not query_terms or not candidate_terms:
            return False
        overlap = len(query_terms & candidate_terms) / max(1, len(query_terms | candidate_terms))
        return overlap >= 0.82

    async def lookup(
        self,
        prompt: str,
        mode: str = "auto",
        threshold: float = SIMILARITY_THRESHOLD,
        org_id: int | None = None,
        task_type: str = "general",
        output_format: str = "",
        workspace_id: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        v2.5.0 -- Hybrid lookup with prefilter + intent matching.

        Returns dict with keys:
            { cache_hit, response, similarity, intent_match, cache_id, prompt_hash, source, age_days }
        or None if no match above threshold.
        """
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not ENABLE_SEMANTIC_CACHE or not wrapper.health.is_available:
            return None

        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()[:16]

        try:
            tenant_scope = self._tenant_scope(org_id)
        except ValueError:
            return None

        # v3.0: Check Prefix Reuse Cache first if prompt is sufficiently long
        if len(prompt) > 200:
            prefix_hash = hashlib.sha256(prompt[:200].encode()).hexdigest()[:16]
            prefix_key = (
                f"sem_cache:prefix:{tenant_scope}:{workspace_id}:{prefix_hash}"
                if workspace_id
                else f"sem_cache:prefix:{tenant_scope}:{prefix_hash}"
            )
            cached_cid = await wrapper.execute(
                lambda r: r.get(prefix_key),
                fallback_value=None,
                timeout=0.15,
                label="prefix_cache_get"
            )
            if cached_cid:
                if isinstance(cached_cid, bytes):
                    cached_cid = cached_cid.decode()
                raw_data = await wrapper.execute(
                    lambda r: r.get(f"sem_cache:vec:{tenant_scope}:{cached_cid}"),
                    fallback_value=None,
                    timeout=0.2,
                    label="prefix_entry_get"
                )
                if raw_data:
                    try:
                        decrypted = _decrypt_payload(raw_data if isinstance(raw_data, str) else raw_data.decode())
                        if decrypted:
                            entry = json.loads(decrypted)
                            stored_vec = entry.get("embedding")
                            # P5-3 FIX: Compute actual embedding similarity before declaring a hit.
                            # Previously returned hardcoded similarity=1.0 and intent_match=True based
                            # only on the first 200 chars — incorrect for prompts with identical headers
                            # but different payloads (e.g. document processing pipelines).
                            if stored_vec and len(stored_vec) == self._embedder.dim:
                                query_vec_prefix = await self._embedder.embed_cached(prompt, prompt_hash)
                                effective_threshold = _get_dynamic_threshold(task_type, threshold)
                                prefix_sim = batch_cosine_similarity(query_vec_prefix, [stored_vec])[0]
                                query_meta_prefix = {"task_type": task_type, "output_format": output_format}
                                prefix_intent_ok = _intent_match(query_meta_prefix, entry.get("meta") or {})
                                if prefix_sim >= effective_threshold:
                                    age_days = (time.time() - float(entry.get("ts") or 0)) / 86400
                                    logger.info(
                                        "Prefix reuse cache hit: prefix_hash=%s sim=%.3f intent=%s",
                                        prefix_hash, prefix_sim, prefix_intent_ok,
                                    )
                                    return {
                                        "cache_hit": True,
                                        "response": entry.get("response"),
                                        "similarity": round(prefix_sim, 4),
                                        "intent_match": prefix_intent_ok,
                                        "cache_id": entry.get("cache_id", ""),
                                        "prompt_hash": entry.get("prompt_hash", ""),
                                        "source": "prefix_reuse",
                                        "age_days": round(age_days, 1),
                                    }
                    except Exception:
                        pass


        # v2.5.0: Cached embedding lookup
        query_vec = await self._embedder.embed_cached(prompt, prompt_hash)

        # v2.5.0: Dynamic threshold based on domain
        effective_threshold = _get_dynamic_threshold(task_type, threshold)

        query_meta = {"task_type": task_type, "output_format": output_format}

        # v3.0: Scope L3 index by workspace_id if available
        idx_key = (
            f"sem_cache:idx:{tenant_scope}:{workspace_id}:{mode}"
            if workspace_id
            else f"sem_cache:idx:{tenant_scope}:{mode}"
        )

        members = await wrapper.execute(
            lambda r: r.zrevrange(idx_key, 0, SEARCH_TOP_N - 1),
            fallback_value=[],
            timeout=0.3,
            label="sem_cache_index_scan",
        )

        if not members:
            return None

        # Batch-fetch vectors (pipeline for efficiency)
        r = wrapper.get_raw_client()
        if not r:
            return None

        best_sim = 0.0
        best_entry = None
        best_intent = False
        best_age_days = 0.0
        best_rejections = 0

        try:
            pipe = r.pipeline()
            for cache_id in members:
                if isinstance(cache_id, bytes):
                    cache_id = cache_id.decode()
                pipe.get(f"sem_cache:vec:{tenant_scope}:{cache_id}")
            results = await asyncio.wait_for(pipe.execute(), timeout=0.4)

            # Parse entries and apply prefilter
            valid_entries = []
            valid_vecs = []
            for raw_data in results:
                if not raw_data:
                    continue
                try:
                    decrypted = _decrypt_payload(raw_data if isinstance(raw_data, str) else raw_data.decode())
                    if not decrypted:
                        continue  # decryption failed (key rotation mismatch) -- treat as miss
                    entry = json.loads(decrypted)
                except (json.JSONDecodeError, TypeError):
                    continue
                stored_vec = entry.get("embedding")
                if not stored_vec or len(stored_vec) != self._embedder.dim:
                    continue

                # v2.5.0 Step 1: Cheap prefilter -- skip distant candidates
                stored_prompt = str(entry.get("prompt") or "")
                jaccard = _token_jaccard(prompt, stored_prompt)
                if jaccard < PREFILTER_JACCARD_MIN:
                    continue  # too different, skip embedding comparison

                valid_entries.append(entry)
                valid_vecs.append(stored_vec)

            # v2.5.0 Step 2: Batch embedding similarity (numpy-vectorized)
            if valid_entries:
                similarities = batch_cosine_similarity(query_vec, valid_vecs)
                
                # Fetch rejection counts for all valid entries concurrently
                rejection_keys = [f"cache:rejections:{e.get('cache_id')}" for e in valid_entries]
                rejection_counts = [0] * len(valid_entries)
                if rejection_keys:
                    try:
                        r_pipe = r.pipeline()
                        for r_key in rejection_keys:
                            r_pipe.get(r_key)
                        rejection_raws = await r_pipe.execute()
                        rejection_counts = [int(x) if x else 0 for x in rejection_raws]
                    except Exception:
                        pass
                
                for sim, entry, rejections in zip(similarities, valid_entries, rejection_counts):
                    stored_prompt = str(entry.get("prompt") or "")
                    age_days = (time.time() - float(entry.get("ts") or 0)) / 86400
                    
                    # Apply reuse decay (-0.005/day) and user rejection penalty (-0.02/rejection)
                    adjusted_sim = sim - (age_days * 0.005) - (rejections * 0.02)
                    
                    if adjusted_sim <= best_sim:
                        continue
                    if not self._is_near_duplicate(prompt, stored_prompt, adjusted_sim):
                        continue

                    # v2.5.0 Step 3: Intent match gate
                    candidate_meta = entry.get("meta") or {}
                    intent_ok = _intent_match(query_meta, candidate_meta)

                    if adjusted_sim > best_sim:
                        best_sim = adjusted_sim
                        best_entry = entry
                        best_intent = intent_ok
                        best_age_days = age_days
                        best_rejections = rejections

        except Exception as exc:
            logger.debug("Semantic cache scan error: %s", exc)
            return None

        if best_entry and best_sim >= effective_threshold:
            # v2.5.0: Intent mismatch blocks the hit for high-precision domains
            if not best_intent and task_type in ("code", "compliance", "medical", "legal"):
                logger.debug(
                    "Semantic cache: high similarity=%.3f but intent mismatch for domain=%s -- rejecting",
                    best_sim, task_type,
                )
                return None

            # Enforce output validation
            cached_response = best_entry.get("response")
            response_text = ""
            if isinstance(cached_response, str):
                response_text = cached_response
            elif isinstance(cached_response, dict):
                try:
                    response_text = cached_response.get("choices", [{}])[0].get("message", {}).get("content", "")
                except Exception:
                    response_text = ""

            if not response_text or not response_text.strip():
                logger.warning("Cache validation failed: empty cached response for cache_id=%s. Invalidating.", best_entry.get("cache_id"))
                try:
                    await r.delete(f"sem_cache:vec:{tenant_scope}:{best_entry.get('cache_id')}")
                    await r.zrem(idx_key, best_entry.get("cache_id"))
                except Exception:
                    pass
                return None

            trimmed_text = response_text.strip()
            if (trimmed_text.startswith("{") and trimmed_text.endswith("}")) or (trimmed_text.startswith("[") and trimmed_text.endswith("]")):
                try:
                    json.loads(trimmed_text)
                except Exception:
                    logger.warning("Cache validation failed: invalid JSON in cached response for cache_id=%s. Invalidating.", best_entry.get("cache_id"))
                    try:
                        await r.delete(f"sem_cache:vec:{tenant_scope}:{best_entry.get('cache_id')}")
                        await r.zrem(idx_key, best_entry.get("cache_id"))
                    except Exception:
                        pass
                    return None

            # Confidence score calculation
            confidence = "low"
            if best_sim >= 0.98 and best_intent:
                confidence = "high"
            elif (best_sim >= 0.95 and best_intent) or best_sim >= 0.98:
                confidence = "medium"

            age_days = best_age_days
            logger.info(
                "Semantic cache hit: similarity=%.3f threshold=%.2f intent_match=%s hash=%s age_days=%.1f rejections=%d confidence=%s",
                best_sim, effective_threshold, best_intent, prompt_hash, age_days, best_rejections, confidence
            )
            return {
                "cache_hit": True,
                "response": best_entry.get("response"),
                "similarity": round(best_sim, 4),
                "intent_match": best_intent,
                "cache_id": best_entry.get("cache_id", ""),
                "prompt_hash": best_entry.get("prompt_hash", ""),
                "source": "semantic_cache",
                "age_days": round(age_days, 1),
                "confidence": confidence,
            }

        return None

    async def lookup_with_age_check(
        self,
        prompt: str,
        mode: str = "auto",
        threshold: float = SIMILARITY_THRESHOLD,
        org_id: int | None = None,
        task_type: str = "general",
        output_format: str = "",
    ) -> tuple[dict | None, bool]:
        """
        v2.5.0 -- Age-aware cache lookup with dynamic thresholds + intent matching.

        Returns (result, needs_revalidation).
        - result is None on cache miss.
        - needs_revalidation is True when: similarity >= STALE_SIMILARITY_THRESHOLD
          AND the entry is older than CACHE_MAX_AGE_DAYS.
        """
        effective_threshold = _get_dynamic_threshold(task_type, threshold)

        if task_type in ("code", "compliance", "medical"):
            reval_threshold = 0.99
        else:
            reval_threshold = STALE_SIMILARITY_THRESHOLD

        result = await self.lookup(
            prompt, mode, effective_threshold, org_id,
            task_type=task_type, output_format=output_format,
        )
        if result is None:
            return None, False

        age_days = result.get("age_days", 0.0)
        similarity = result.get("similarity", 0.0)
        needs_revalidation = (
            similarity >= reval_threshold
            and age_days > CACHE_MAX_AGE_DAYS
        )
        if needs_revalidation:
            logger.info(
                "Semantic cache: stale hit (age=%.1fd sim=%.3f). Flagging for background revalidation.",
                age_days, similarity,
            )
        return result, needs_revalidation

    async def record_rejection(self, cache_id: str) -> None:
        """
        Record a user rejection (thumbs down) for a cached entry, adding a penalty to its trust score.
        """
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if wrapper.health.is_available:
            r = wrapper.get_raw_client()
            if r:
                try:
                    await r.incr(f"cache:rejections:{cache_id}")
                    logger.info("SemanticCache: recorded rejection penalty for cache_id=%s", cache_id)
                except Exception as exc:
                    logger.debug("Failed to record cache rejection: %s", exc)

    async def store(
        self,
        prompt: str,
        response: Any,
        mode: str = "auto",
        ttl: int = CACHE_TTL_SECONDS,
        org_id: int | None = None,
        task_type: str = "general",
        output_format: str = "",
        user_id: int | None = None,
        workspace_id: Optional[int] = None,
    ) -> Optional[str]:
        """
        v2.5.0 -- Store prompt+response with embedding vector, intent metadata, and optional user mapping.
        Returns the cache_id if stored successfully, None otherwise.
        """
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not ENABLE_SEMANTIC_CACHE or not wrapper.health.is_available:
            return None

        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()[:16]

        # Generate embedding (with caching)
        vec = await self._embedder.embed_cached(prompt, prompt_hash)

        try:
            tenant_scope = self._tenant_scope(org_id)
        except ValueError:
            return None

        # AI-COST-4 FIX: Apply jitter to TTL so entries don't all expire at once.
        effective_ttl = _jittered_ttl(ttl)

        cache_id = f"{tenant_scope}:{mode}:{prompt_hash}:{int(time.time())}"

        entry = {
            "cache_id": cache_id,
            "embedding": vec,
            "prompt": prompt,
            "response": response,
            "prompt_hash": prompt_hash,
            "mode": mode,
            "org_id": org_id,
            "ts": int(time.time()),
            "workspace_id": workspace_id,
            # v2.5.0: Intent metadata for matching
            "meta": {
                "task_type": task_type,
                "output_format": output_format,
            },
        }

        r = wrapper.get_raw_client()
        if not r:
            return None

        try:
            pipe = r.pipeline()
            # Store vector + response (AI-COST-4: use jittered TTL)
            vec_key = f"sem_cache:vec:{tenant_scope}:{cache_id}"
            pipe.setex(vec_key, effective_ttl, _encrypt_payload(json.dumps(entry, separators=(",", ":"))))
            
            # v3.0: Add to workspace index if available, otherwise default
            idx_key = (
                f"sem_cache:idx:{tenant_scope}:{workspace_id}:{mode}"
                if workspace_id
                else f"sem_cache:idx:{tenant_scope}:{mode}"
            )
            pipe.zadd(idx_key, {cache_id: time.time()})
            # Evict oldest if over capacity
            pipe.zremrangebyrank(idx_key, 0, -(MAX_ENTRIES_PER_MODE + 1))
            pipe.expire(idx_key, ttl + 3600)

            # v3.0: Cache prefix reuse mappings
            if len(prompt) > 200:
                prefix_hash = hashlib.sha256(prompt[:200].encode()).hexdigest()[:16]
                prefix_key = (
                    f"sem_cache:prefix:{tenant_scope}:{workspace_id}:{prefix_hash}"
                    if workspace_id
                    else f"sem_cache:prefix:{tenant_scope}:{prefix_hash}"
                )
                pipe.setex(prefix_key, ttl, cache_id)

            # Store user cache mapping for compliance Right to be Forgotten
            if user_id:
                user_idx_key = f"sem_cache:user_index:{user_id}"
                pipe.zadd(user_idx_key, {cache_id: time.time()})
                pipe.expire(user_idx_key, ttl + 3600)

            await asyncio.wait_for(pipe.execute(), timeout=0.5)

            logger.debug("Semantic cache stored: id=%s mode=%s task=%s user_id=%s workspace=%s", cache_id, mode, task_type, user_id, workspace_id)
            return cache_id

        except Exception as exc:
            logger.debug("Semantic cache store error: %s", exc)
            return None

    async def invalidate(self, mode: str = "auto", org_id: int | None = None) -> int:
        """Remove all cached entries for a mode. Returns count removed."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not ENABLE_SEMANTIC_CACHE or not wrapper.health.is_available:
            return 0

        try:
            tenant_scope = self._tenant_scope(org_id)
        except ValueError:
            return 0
        idx_key = f"sem_cache:idx:{tenant_scope}:{mode}"
        members = await wrapper.execute(
            lambda r: r.zrange(idx_key, 0, -1),
            fallback_value=[],
            label="sem_cache_invalidate",
        )

        r = wrapper.get_raw_client()
        if not r or not members:
            return 0

        try:
            pipe = r.pipeline()
            for cache_id in members:
                if isinstance(cache_id, bytes):
                    cache_id = cache_id.decode()
                pipe.delete(f"sem_cache:vec:{tenant_scope}:{cache_id}")
            pipe.delete(idx_key)
            await asyncio.wait_for(pipe.execute(), timeout=1.0)
            return len(members)
        except Exception:
            return 0

    async def stats(self, mode: str = "auto", org_id: int | None = None) -> dict:
        """Return cache statistics for observability."""
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        if not ENABLE_SEMANTIC_CACHE:
            return {"mode": mode, "enabled": False}
        if not wrapper.health.is_available:
            return {"error": "redis_unavailable"}

        try:
            tenant_scope = self._tenant_scope(org_id)
        except ValueError:
            return {"mode": mode, "enabled": True, "error": "missing_org_id"}
        idx_key = f"sem_cache:idx:{tenant_scope}:{mode}"
        count = await wrapper.execute(
            lambda r: r.zcard(idx_key),
            fallback_value=0,
            label="sem_cache_stats",
        )
        return {
            "mode": mode,
            "tenant_scope": tenant_scope,
            "enabled": True,
            "entries": count,
            "max_entries": MAX_ENTRIES_PER_MODE,
            "embedding_dim": self._embedder.dim,
            "similarity_threshold": SIMILARITY_THRESHOLD,
            "embedder": "sentence-transformers" if _st_available else "local-ngram",
            "numpy_accelerated": _numpy_available,
        }


# ── Singleton ──────────────────────────────────────────────────
_semantic_cache: Optional[SemanticCache] = None


def get_semantic_cache() -> SemanticCache:
    global _semantic_cache
    if _semantic_cache is None:
        _semantic_cache = SemanticCache()
    return _semantic_cache


SemanticCacheService = SemanticCache


class MultiLayerCache:
    """
    v3.0.0 -- Multi-Layer Semantic Cache Pipeline
    Layer 1: Exact Cache       exact prompt hash          TTL 24h
    Layer 2: Semantic Cache    embedding similarity        TTL 24h
    Layer 3: Org Cache         team-shared prompt reuse   TTL 12h
    Layer 4: Context Fragment  repeated code/doc context  TTL 6h
    Layer 5: Tool Result       external API response      TTL 30min
    """

    def __init__(self, semantic_cache: SemanticCache = None):
        self.semantic_cache = semantic_cache or get_semantic_cache()

    async def lookup(
        self,
        prompt: str,
        user_id: str,
        org_id: int,
        mode: str = "auto",
        task_type: str = "general",
        output_format: str = "",
        workspace_id: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if not ENABLE_SEMANTIC_CACHE or not wrapper.health.is_available:
            return None

        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()[:16]

        # L1: Exact Cache
        l1_key = f"cache:l1:exact:{user_id}:{prompt_hash}"
        try:
            raw = await wrapper.execute(lambda r: r.get(l1_key), fallback_value=None, label="l1_cache")
            if raw:
                logger.info("MultiLayerCache: L1 Exact hit")
                return {"cache_hit": True, "layer": "L1", "response": json.loads(raw)}
        except Exception:
            pass

        # L2: Semantic Cache
        l2_res = await self.semantic_cache.lookup(prompt, mode=f"l2:{user_id}:{mode}", threshold=SIMILARITY_THRESHOLD, org_id=org_id, task_type=task_type, output_format=output_format, workspace_id=workspace_id)
        if l2_res:
            logger.info("MultiLayerCache: L2 Semantic hit")
            l2_res["layer"] = "L2"
            return l2_res
            
        # L3: Org Cache
        l3_res = await self.semantic_cache.lookup(prompt, mode=f"l3:org:{mode}", threshold=SIMILARITY_THRESHOLD, org_id=org_id, task_type=task_type, output_format=output_format, workspace_id=workspace_id)
        if l3_res:
            logger.info("MultiLayerCache: L3 Org hit")
            l3_res["layer"] = "L3"
            return l3_res
            
        return None

    async def lookup_context_fragment(self, fragment_text: str, org_id: int) -> Optional[Dict[str, Any]]:
        # L4: Context Fragment cache
        return await self.semantic_cache.lookup(fragment_text, mode="l4:context", threshold=0.99, org_id=org_id, task_type="code")

    async def store_context_fragment(self, fragment_text: str, response: Any, org_id: int):
        await self.semantic_cache.store(fragment_text, response, mode="l4:context", ttl=21600, org_id=org_id, task_type="code")

    async def lookup_tool_result(self, tool_call: str, org_id: int) -> Optional[Dict[str, Any]]:
        # L5: Tool Result cache
        return await self.semantic_cache.lookup(tool_call, mode="l5:tool", threshold=0.99, org_id=org_id, task_type="general")

    async def store_tool_result(self, tool_call: str, response: Any, org_id: int):
        await self.semantic_cache.store(tool_call, response, mode="l5:tool", ttl=1800, org_id=org_id, task_type="general")

    async def store(self, prompt: str, response: Any, user_id: str, org_id: int, mode: str = "auto", task_type: str = "general", output_format: str = "", workspace_id: Optional[int] = None):
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()
        if not ENABLE_SEMANTIC_CACHE or not wrapper.health.is_available:
            return None
            
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()[:16]
        l1_key = f"cache:l1:exact:{user_id}:{prompt_hash}"
        try:
            await wrapper.execute(lambda r: r.setex(l1_key, 86400, json.dumps(response)), label="l1_store")
        except Exception:
            pass
        
        # Store in L2 (user semantic)
        await self.semantic_cache.store(prompt, response, mode=f"l2:{user_id}:{mode}", ttl=86400, org_id=org_id, task_type=task_type, output_format=output_format, workspace_id=workspace_id)
        # Store in L3 (org semantic)
        await self.semantic_cache.store(prompt, response, mode=f"l3:org:{mode}", ttl=43200, org_id=org_id, task_type=task_type, output_format=output_format, workspace_id=workspace_id)


_multi_layer_cache: Optional[MultiLayerCache] = None

def get_multi_layer_cache() -> MultiLayerCache:
    global _multi_layer_cache
    if _multi_layer_cache is None:
        _multi_layer_cache = MultiLayerCache()
    return _multi_layer_cache


async def purge_user_cache(user_id: int):
    """
    Purge all semantic cache keys, L1 exact cache keys, vector entries,
    and index mappings associated with a specific user.
    """
    from services.redis_client_wrapper import get_redis_wrapper
    wrapper = get_redis_wrapper()
    if not wrapper.health.is_available:
        return
    r = wrapper.get_raw_client()
    if not r:
        return

    try:
        pipe = r.pipeline()
        
        # 1. Clear L1 exact keys
        l1_pattern = f"cache:l1:exact:{user_id}:*"
        cursor = 0
        l1_keys = []
        while True:
            cursor, keys = await r.scan(cursor, match=l1_pattern, count=100)
            l1_keys.extend(keys)
            if cursor == 0:
                break
        
        for k in l1_keys:
            pipe.delete(k)

        # 2. Clear semantic vector keys using the user index
        user_idx_key = f"sem_cache:user_index:{user_id}"
        cache_ids = await r.zrange(user_idx_key, 0, -1)
        if cache_ids:
            for cid in cache_ids:
                if isinstance(cid, bytes):
                    cid = cid.decode()
                # cid format: tenant_scope:mode:prompt_hash:ts
                parts = cid.split(":")
                if len(parts) >= 2:
                    tenant_scope = parts[0]
                    mode = parts[1]
                    pipe.delete(f"sem_cache:vec:{tenant_scope}:{cid}")
                    pipe.zrem(f"sem_cache:idx:{tenant_scope}:{mode}", cid)
            
            pipe.delete(user_idx_key)
            
        await pipe.execute()
        logger.info("Purged %d cache entries for user_id=%s", len(l1_keys) + len(cache_ids), user_id)
    except Exception as exc:
        logger.error("Failed to purge user semantic cache: %s", exc)

