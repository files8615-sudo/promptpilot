"""
Context Optimizer -- Phase 1.3

Trims conversation history and extracts key facts.
Prevents LLM calls from receiving stale, irrelevant context
that bloats prompts and wastes tokens.

Strategy:
- Keep only last N relevant turns (sliding window)
- Extract key facts from older turns instead of passing raw text
- Score relevance against current query using TF-IDF-inspired overlap
- Hard cap: never pass more than MAX_CONTEXT_TOKENS tokens of history
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


MAX_CONTEXT_TOKENS = int(400)   # absolute hard cap (~1600 chars)
MAX_HISTORY_TURNS = 6           # sliding window: last N user+assistant pairs
MIN_RELEVANCE_SCORE = 0.15      # drop turns below this relevance threshold


@dataclass
class Turn:
    role: str           # "user" | "assistant" | "system"
    content: str
    turn_index: int     # original position in conversation


@dataclass
class OptimizedContext:
    facts: list[str]                  # extracted key facts from old turns
    recent_turns: list[dict]          # last N turns as {"role": ..., "content": ...}
    dropped_turns: int                # how many turns were dropped
    total_tokens_estimate: int        # estimated token count of output
    reduction_pct: float              # percentage reduction from raw history


class ContextOptimizer:
    """
    Optimize conversation context for LLM injection.

    Usage:
        optimizer = ContextOptimizer()
        ctx = optimizer.optimize(
            history=[{"role": "user", "content": "..."}, ...],
            current_query="How do I handle rate limiting?",
        )
        # Use ctx.facts as context_facts in PromptBuilder
        # Use ctx.recent_turns as the message history
    """

    def __init__(
        self,
        max_history_turns: int = MAX_HISTORY_TURNS,
        max_context_tokens: int = MAX_CONTEXT_TOKENS,
        min_relevance: float = MIN_RELEVANCE_SCORE,
    ):
        self.max_history_turns = max_history_turns
        self.max_context_tokens = max_context_tokens
        self.min_relevance = min_relevance

    def optimize(
        self,
        history: list[dict],
        current_query: str = "",
    ) -> OptimizedContext:
        """
        Process conversation history into optimized context.

        Parameters
        ----------
        history       List of {"role": ..., "content": ...} dicts (oldest first).
        current_query The current user request (used for relevance scoring).
        """
        if not history:
            return OptimizedContext(
                facts=[], recent_turns=[], dropped_turns=0,
                total_tokens_estimate=0, reduction_pct=0.0
            )

        raw_token_estimate = sum(len(t.get("content", "")) // 4 for t in history)
        turns = [
            Turn(role=t.get("role", "user"), content=t.get("content", ""), turn_index=i)
            for i, t in enumerate(history)
        ]

        # Step 1: Split into recent (keep as-is) and older (extract facts)
        recent = turns[-self.max_history_turns:]
        older = turns[: -self.max_history_turns] if len(turns) > self.max_history_turns else []

        # Step 2: Score older turns by relevance to current query
        if current_query and older:
            query_tokens = self._tokenize(current_query)
            older = [t for t in older if self._relevance(t.content, query_tokens) >= self.min_relevance]

        # Step 3: Extract key facts from relevant older turns
        facts = []
        for turn in older:
            extracted = self._extract_facts(turn.content)
            facts.extend(extracted)

        # Dedup facts
        facts = self._dedup_facts(facts)

        # Step 4: Enforce token budget on recent turns
        recent_msgs = []
        budget = self.max_context_tokens
        for turn in reversed(recent):  # most recent first
            tok = self._token_estimate(turn.content)
            if tok > budget:
                # Truncate this turn's content to fit budget
                truncated = turn.content[: budget * 4]
                recent_msgs.insert(0, {"role": turn.role, "content": truncated + "…"})
                budget = 0
            else:
                recent_msgs.insert(0, {"role": turn.role, "content": turn.content})
                budget -= tok
            if budget <= 0:
                break

        dropped = len(turns) - len(recent) - len([t for t in older])
        out_tokens = sum(self._token_estimate(m["content"]) for m in recent_msgs)
        out_tokens += sum(len(f) // 4 for f in facts)
        reduction = max(0.0, (1 - out_tokens / max(raw_token_estimate, 1)) * 100)

        return OptimizedContext(
            facts=facts,
            recent_turns=recent_msgs,
            dropped_turns=max(0, dropped),
            total_tokens_estimate=out_tokens,
            reduction_pct=round(reduction, 1),
        )

    # ── Private helpers ────────────────────────────────────────

    def _extract_facts(self, text: str) -> list[str]:
        """
        Extract key facts from a text block.
        Strategy: take sentences containing notable signals
        (numbers, names, constraints, decisions).
        """
        sentences = re.split(r"(?<=[.!?])\s+", text)
        _SIGNAL_PATTERNS = re.compile(
            r"\b(\d+|must|should|require|limit|max|min|never|always|"
            r"constraint|rule|decision|api|error|fail|timeout|retry)\b",
            re.IGNORECASE,
        )
        facts = []
        for s in sentences:
            s = s.strip()
            if not s or len(s) < 15:
                continue
            if _SIGNAL_PATTERNS.search(s):
                # Trim to 100 chars for efficiency
                facts.append(s[:100])
        return facts[:5]  # max 5 facts per turn

    def _dedup_facts(self, facts: list[str]) -> list[str]:
        seen: list[str] = []
        for fact in facts:
            tok = set(fact.lower().split())
            if not any(
                len(tok & set(s.lower().split())) / max(len(tok | set(s.lower().split())), 1) > 0.75
                for s in seen
            ):
                seen.append(fact)
        return seen[:15]  # global cap: 15 facts total

    def _relevance(self, text: str, query_tokens: set[str]) -> float:
        """Token overlap between text and query."""
        text_tokens = self._tokenize(text)
        if not text_tokens or not query_tokens:
            return 0.0
        return len(query_tokens & text_tokens) / len(query_tokens)

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        # Simple word tokenizer, skip stop words
        _STOP = {"the", "a", "an", "is", "are", "was", "were", "in", "on", "at",
                  "to", "of", "for", "and", "or", "but", "it", "this", "that"}
        return {w.lower() for w in re.findall(r"\b\w+\b", text) if w.lower() not in _STOP}

    @staticmethod
    def _token_estimate(text: str) -> int:
        return max(1, len(text) // 4)


# ── Singleton ──────────────────────────────────────────────────
_optimizer: Optional[ContextOptimizer] = None


def get_context_optimizer() -> ContextOptimizer:
    global _optimizer
    if _optimizer is None:
        _optimizer = ContextOptimizer()
    return _optimizer
