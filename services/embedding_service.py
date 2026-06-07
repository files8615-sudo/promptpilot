"""
Embedding service for generating and caching text embeddings.
"""
import hashlib
import json
import logging
from typing import List

from shared_state import redis_client
from services.semantic_cache import LocalEmbedder, cosine_similarity

logger = logging.getLogger(__name__)


class EmbeddingService:
    """
    Service for generating and caching text embeddings.
    Uses model embeddings (mock or real via LLM API).
    """

    def __init__(self, redis=None, llm_service=None):
        self.redis = redis or redis_client
        self.llm_service = llm_service
        self.embedding_model = "text-embedding-3-small"
        self.embedding_dim = 128
        self._embedder = LocalEmbedder(dim=self.embedding_dim)

    async def get_embedding(self, text: str) -> List[float]:
        """
        Get embedding for text, using cache if available.
        """
        try:
            # Create cache key
            cache_key = f"embedding:{hashlib.md5(text.encode()).hexdigest()}"

            # Try to get from cache
            cached = await self.redis.get(cache_key)
            if cached:
                try:
                    return json.loads(cached)
                except json.JSONDecodeError:
                    pass

            # Generate embedding (mock or real)
            embedding = await self._generate_embedding(text)

            # Cache for 7 days
            await self.redis.setex(
                cache_key,
                604800,  # 7 days
                json.dumps(embedding),
            )

            return embedding

        except Exception as e:
            logger.error(f"Error getting embedding: {e}")
            # Return a deterministic fallback vector on error (fail open)
            return self._embedder.embed(text)

    async def _generate_embedding(self, text: str) -> List[float]:
        """
        Generate embedding for text.
        Currently returns mock embeddings (deterministic hash-based).
        In production, would call OpenAI embedding API or local model.
        """
        try:
            # For now, use hash-based deterministic mock embedding.
            # In production: await self.llm_service.embed(text)
            return self._embedder.embed(text)

        except Exception as e:
            logger.error(f"Error generating embedding: {e}")
            return self._embedder.embed(text)

    def cosine_similarity(self, vec1: List[float], vec2: List[float]) -> float:
        """
        Compute cosine similarity between two vectors.
        """
        try:
            return cosine_similarity(vec1, vec2)
        except Exception as e:
            logger.error(f"Error computing cosine similarity: {e}")
            return 0.0

    async def get_embeddings_batch(self, texts: List[str]) -> List[List[float]]:
        """
        Get embeddings for multiple texts efficiently.
        """
        embeddings = []
        for text in texts:
            embedding = await self.get_embedding(text)
            embeddings.append(embedding)
        return embeddings
