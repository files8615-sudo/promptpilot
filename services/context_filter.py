"""
Context filter service for token-efficient prompt pruning.
"""
import logging
import re
from typing import Tuple, List

logger = logging.getLogger(__name__)


class ContextFilter:
    """
    Prunes context using embedding-based token scoring.
    Removes lowest-signal tokens iteratively until target reached.
    """

    def __init__(self):
        self.min_tokens = 50  # Always keep minimum tokens

    def prune_context(
        self,
        context: str,
        query: str,
        target_tokens: int = 1000,
    ) -> Tuple[str, List[str], float]:
        """
        Prune context to target token count.
        Returns (pruned_context, removed_tokens, compression_ratio).
        """
        try:
            # Tokenize (simple word-based tokenization for demo)
            tokens = self._tokenize(context)
            removed = []

            if len(tokens) <= target_tokens:
                return context, removed, 1.0

            # Score tokens by relevance to query
            query_tokens = set(self._tokenize(query))
            token_scores = []

            for i, token in enumerate(tokens):
                score = self._compute_token_score(
                    token,
                    query_tokens,
                    tokens,
                    i,
                )
                token_scores.append((i, token, score))

            # Sort by score (lowest first) for removal
            token_scores.sort(key=lambda x: x[2])

            # Remove lowest-scoring tokens
            removal_count = len(tokens) - target_tokens
            indices_to_remove = set()

            for i, (idx, token, score) in enumerate(token_scores):
                if i >= removal_count or len(tokens) - len(indices_to_remove) <= self.min_tokens:
                    break
                indices_to_remove.add(idx)
                removed.append(token)

            # Reconstruct context
            pruned_tokens = [t for i, t in enumerate(tokens) if i not in indices_to_remove]
            pruned_context = " ".join(pruned_tokens)

            compression_ratio = len(pruned_tokens) / len(tokens)

            logger.info(
                f"Pruned context from {len(tokens)} to {len(pruned_tokens)} tokens "
                f"(compression: {compression_ratio:.2%})"
            )

            return pruned_context, removed, compression_ratio

        except Exception as e:
            logger.error(f"Error pruning context: {e}")
            # Fail open - return original context
            return context, [], 1.0

    def _tokenize(self, text: str) -> List[str]:
        """Simple whitespace tokenization."""
        # Remove extra whitespace and split
        return text.split()

    def _compute_token_score(
        self,
        token: str,
        query_tokens: set,
        all_tokens: list,
        position: int,
    ) -> float:
        """
        Compute relevance score for a token (0-1, higher = more important).
        Factors: query relevance, position, frequency.
        """
        try:
            score = 0.0

            # Factor 1: Query relevance (highest weight)
            token_lower = token.lower().strip(".,!?;:")
            if token_lower in query_tokens:
                score += 0.5
            elif any(token_lower.startswith(qt) for qt in query_tokens):
                score += 0.3

            # Factor 2: Position bias (beginning/end more important)
            pos_ratio = position / max(len(all_tokens), 1)
            if pos_ratio < 0.2 or pos_ratio > 0.8:
                score += 0.2

            # Factor 3: Frequency (repeated tokens important)
            frequency = all_tokens.count(token)
            freq_score = min(frequency / 5.0, 0.3)
            score += freq_score

            # Factor 4: Token length (longer tokens usually more informative)
            if len(token) > 5:
                score += 0.1

            return min(score, 1.0)

        except Exception as e:
            logger.error(f"Error computing token score: {e}")
            return 0.5
