"""
Streaming Cost Interruption — Real-time stream monitor.
Detects runaway loops or budget overruns to abort streaming calls early.
"""
from __future__ import annotations

import logging
from collections import Counter
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)

class StreamMonitor:
    """
    Monitors streaming response chunks to prevent runaway generations.
    Identifies:
      1. Hard token budget limit exceeded
      2. Runaway token repetition (loops / hallucination babble)
      3. Low confidence triggers (if applicable)
    """
    def __init__(self, max_tokens: int, repetition_threshold: int = 15) -> None:
        self.max_tokens = max_tokens
        self.repetition_threshold = repetition_threshold
        self.tokens_seen: List[str] = []
        self.total_tokens = 0

    def check_chunk(self, chunk: str) -> Tuple[bool, Optional[str]]:
        """
        Verify the next token/chunk of text.
        Returns:
            (should_terminate: bool, reason_str: Optional[str])
        """
        if not chunk:
            return False, None

        self.total_tokens += 1
        self.tokens_seen.append(chunk)

        # 1. Check maximum budget cap
        if self.total_tokens >= self.max_tokens:
            return True, f"budget_exceeded:{self.max_tokens}"

        # Keep history bounded
        if len(self.tokens_seen) > 30:
            self.tokens_seen.pop(0)

        # 2. Detect Runaway Repetitions
        # Check if a single token is repeated excessively in a sliding window
        if len(self.tokens_seen) >= 8:
            # Check for immediate consecutive same-token repetition
            consecutive_count = 1
            last_t = self.tokens_seen[-1]
            for t in reversed(self.tokens_seen[:-1]):
                if t == last_t:
                    consecutive_count += 1
                else:
                    break
            if consecutive_count >= 8:
                return True, f"runaway_consecutive_repetition:{last_t}"

            # Check for sliding window repetition (e.g. "word word word" or "abababab")
            # Analyze n-grams of size 1 and 2
            counter_1 = Counter(self.tokens_seen[-10:])
            if counter_1:
                most_common_1, count_1 = counter_1.most_common(1)[0]
                if count_1 >= 7:
                    return True, f"runaway_window_repetition:{most_common_1}"

            # Check for repeated 2-token sequence (e.g., ab ab ab ab)
            if len(self.tokens_seen) >= 12:
                two_grams = []
                for i in range(len(self.tokens_seen) - 1):
                    two_grams.append((self.tokens_seen[i], self.tokens_seen[i+1]))
                counter_2 = Counter(two_grams[-8:])
                if counter_2:
                    most_common_2, count_2 = counter_2.most_common(1)[0]
                    if count_2 >= 3:
                        return True, f"runaway_sequence_repetition:{most_common_2}"

        return False, None
