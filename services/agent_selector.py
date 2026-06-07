"""
Agent selector service for complexity-based tiered routing.
"""
import logging
import re
from enum import Enum
from typing import Tuple

logger = logging.getLogger(__name__)


class ComplexityLevel(str, Enum):
    """Query complexity classification."""
    AUTO = "auto"
    BASIC = "basic"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"
    EXPERT = "expert"


class AgentConfig:
    """Configuration for tiered agent routing."""

    def __init__(
        self,
        model: str,
        max_tokens: int,
        temperature: float,
        tier: int,
    ):
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.tier = tier


class AgentSelector:
    """
    Selects agent tier based on query complexity.
    Tier 1 (Advanced): GPT-4o - high-end synthesis
    Tier 2 (Intermediate): GPT-4o-mini - retrieval, formatting
    Tier 3 (Basic): Smaller LLM - simple patterns, cache hits
    """

    def __init__(self):
        self.tier_configs = {
            ComplexityLevel.BASIC: AgentConfig(
                model="gpt-3.5-turbo",
                max_tokens=512,
                temperature=0.3,
                tier=3,
            ),
            ComplexityLevel.INTERMEDIATE: AgentConfig(
                model="gpt-4o-mini",
                max_tokens=1024,
                temperature=0.5,
                tier=2,
            ),
            ComplexityLevel.ADVANCED: AgentConfig(
                model="gpt-4o",
                max_tokens=2048,
                temperature=0.7,
                tier=1,
            ),
            ComplexityLevel.EXPERT: AgentConfig(
                model="gpt-4o",
                max_tokens=4096,
                temperature=0.8,
                tier=1,
            ),
        }

    def classify_complexity(self, query: str) -> Tuple[ComplexityLevel, float]:
        """
        Classify query complexity and return confidence score.
        Uses heuristics: length, vocabulary, special characters.
        """
        try:
            query_lower = query.lower()

            # Complexity indicators
            indicators = {
                "expert": [
                    r"algorithm", r"optimize", r"architecture", r"design pattern",
                    r"data structure", r"concurrency", r"distributed", r"async",
                    r"performance", r"scalability", r"security", r"encryption",
                    r"machine learning", r"neural network", r"deep learning",
                ],
                "advanced": [
                    r"implement", r"refactor", r"test", r"debug",
                    r"api", r"database", r"cache", r"queue",
                    r"authentication", r"validation", r"error handling",
                    r"async", r"promise", r"callback",
                ],
                "intermediate": [
                    r"how to", r"what is", r"explain", r"tutorial",
                    r"function", r"method", r"variable", r"parameter",
                    r"loop", r"condition", r"syntax",
                ],
                "basic": [
                    r"format", r"style", r"comment", r"indent",
                    r"simple", r"basic", r"beginner",
                ],
            }

            scores = {level: 0.0 for level in ComplexityLevel}

            # Check for indicator matches
            for level, patterns in indicators.items():
                for pattern in patterns:
                    if re.search(pattern, query_lower):
                        scores[level] += 1.0

            # Normalize by query length (longer queries tend to be more complex)
            length_factor = min(len(query) / 200.0, 2.0)

            # Count punctuation and symbols (code-like complexity)
            symbol_count = sum(1 for c in query if c in "()[]{}:;<>=-+*")
            symbol_factor = min(symbol_count / 10.0, 2.0)

            # Adjust scores
            scores[ComplexityLevel.EXPERT.value] *= 1.5 + length_factor + symbol_factor
            scores[ComplexityLevel.ADVANCED.value] *= 1.2 + length_factor * 0.5
            scores[ComplexityLevel.INTERMEDIATE.value] *= 1.0 + symbol_factor * 0.3
            scores[ComplexityLevel.BASIC.value] *= 1.0

            # Find max scoring level
            best_level = max(scores, key=scores.get)
            max_score = scores[best_level]

            # Normalize confidence (0-1)
            total = sum(scores.values())
            confidence = max_score / max(total, 1.0)

            # Map string to enum
            complexity_map = {
                "expert": ComplexityLevel.EXPERT,
                "advanced": ComplexityLevel.ADVANCED,
                "intermediate": ComplexityLevel.INTERMEDIATE,
                "basic": ComplexityLevel.BASIC,
            }

            return complexity_map.get(best_level, ComplexityLevel.AUTO), confidence

        except Exception as e:
            logger.error(f"Error classifying complexity: {e}")
            return ComplexityLevel.AUTO, 0.5

    def select_agent_tier(
        self,
        query: str,
        user_tier: str = "free",
    ) -> AgentConfig:
        """
        Select agent tier based on query complexity and user tier.
        """
        try:
            complexity, confidence = self.classify_complexity(query)

            # Map user tier to available complexity levels
            tier_limits = {
                "free": [ComplexityLevel.BASIC, ComplexityLevel.INTERMEDIATE],
                "pro": [ComplexityLevel.BASIC, ComplexityLevel.INTERMEDIATE, ComplexityLevel.ADVANCED],
                "premium": [c for c in ComplexityLevel],
            }

            available_levels = tier_limits.get(user_tier, [ComplexityLevel.BASIC])

            # Select highest available complexity
            if complexity in available_levels:
                selected_level = complexity
            else:
                # Use highest available tier
                selected_level = available_levels[-1]

            config = self.tier_configs[selected_level]

            logger.info(
                f"Selected tier {config.tier} ({config.model}) "
                f"for complexity {complexity} (confidence: {confidence:.2f})"
            )

            return config

        except Exception as e:
            logger.error(f"Error selecting agent tier: {e}")
            # Fail open with intermediate tier
            return self.tier_configs[ComplexityLevel.INTERMEDIATE]
