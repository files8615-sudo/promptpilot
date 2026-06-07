"""
services/routing/prompt_optimizer.py
──────────────────────────────────────
Prompt Optimizer & Efficiency Scorer

Calculates a 0-100 score for a prompt and breaks down efficiency across
5 dimensions:

  1. token_efficiency         — information density, word/char ratio
  2. cacheability             — volatile keywords, time-sensitivity
  3. routing_friendliness     — how easy cheap-tier routing finds it
  4. ambiguity_score          — clarity, specificity, lack of contradiction
  5. escalation_probability   — estimated likelihood of requiring premium model

This service uses fast, synchronous heuristics to ensure zero-latency
UI feedback for the Prompt Optimization Score panel.

Example output:
  Prompt Efficiency: 84/100
    Token Efficiency:          91
    Cacheability:              80
    Routing Friendliness:      70
    Ambiguity Score:           95  ← higher = less ambiguous (better)
    Escalation Probability:    84  ← higher = less likely to escalate (better)
"""
from __future__ import annotations

import re
import math
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class PromptEfficiencyResult:
    overall_score:                  int   # 0 - 100  (weighted composite)
    token_efficiency_score:         int   # 0 - 100
    cacheability_score:             int   # 0 - 100
    routing_friendliness_score:     int   # 0 - 100
    ambiguity_score:                int   # 0 - 100  (100 = crystal clear)
    escalation_probability_score:   int   # 0 - 100  (100 = very unlikely to escalate)
    recommendations: List[str] = field(default_factory=list)

    # Legacy alias kept for backwards compatibility
    @property
    def verbosity_reduction_score(self) -> int:
        return self.token_efficiency_score

    def to_dict(self) -> dict:
        return {
            "overall_score":                self.overall_score,
            "token_efficiency_score":       self.token_efficiency_score,
            "cacheability_score":           self.cacheability_score,
            "routing_friendliness_score":   self.routing_friendliness_score,
            "ambiguity_score":              self.ambiguity_score,
            "escalation_probability_score": self.escalation_probability_score,
            # legacy field names kept for API backwards compat
            "verbosity_reduction_score":    self.token_efficiency_score,
            "recommendations":              self.recommendations,
        }


class PromptOptimizer:
    """Zero-latency heuristic-based prompt scoring engine.

    Scoring weights (must sum to 1.0):
      token_efficiency        0.20
      cacheability            0.20
      routing_friendliness    0.20
      ambiguity               0.20
      escalation_prob         0.20
    """

    # Volatile keywords that reduce cache hit probability
    VOLATILE_KEYWORDS = {
        "now", "current", "today", "tomorrow", "yesterday",
        "latest", "random", "timestamp", "datetime", "right now",
        "this week", "this month", "recently", "just released",
    }

    # Action verbs that make prompts cheap-tier friendly
    ROUTING_FRIENDLY_KEYWORDS = {
        "summarize", "translate", "format", "extract", "convert",
        "parse", "rephrase", "list", "classify", "categorize",
        "count", "rename", "rewrite", "fix typos",
    }

    # Keywords signalling ambiguity (hedge words, vague quantifiers)
    AMBIGUITY_SIGNALS = {
        "somehow", "something", "anything", "whatever", "whichever",
        "maybe", "perhaps", "kind of", "sort of", "i think", "i guess",
        "not sure", "unclear", "don't know", "etc", "and so on",
        "like this", "similar", "a bit",
    }

    # Keywords strongly associated with complex / expensive reasoning
    ESCALATION_SIGNALS = {
        # Multi-step reasoning
        "step by step", "prove", "derive", "formal proof",
        "analyze in depth", "thorough analysis", "comprehensive",
        "implement from scratch", "architect", "design system",
        # Long output tasks
        "write a full", "complete implementation", "entire codebase",
        "detailed report", "white paper", "thesis",
        # Ambiguous high-stakes tasks
        "production ready", "enterprise grade", "mission critical",
    }

    # Weights for composite score
    _W = {
        "token":       0.20,
        "cache":       0.20,
        "routing":     0.20,
        "ambiguity":   0.20,
        "escalation":  0.20,
    }

    def score_prompt(self, text: str) -> PromptEfficiencyResult:
        if not text or not text.strip():
            return PromptEfficiencyResult(
                overall_score=0,
                token_efficiency_score=0,
                cacheability_score=0,
                routing_friendliness_score=0,
                ambiguity_score=0,
                escalation_probability_score=0,
                recommendations=["Prompt is empty."],
            )

        text_norm = text.strip()
        text_lower = text_norm.lower()
        words = text_lower.split()
        word_count = len(words)
        char_count = len(text_norm)
        recs: List[str] = []

        # ── 1. Token Efficiency ────────────────────────────────────────────────
        token_efficiency = 100

        if word_count <= 5:
            token_efficiency = 50
            recs.append("Prompt is very short; add context for better accuracy.")
        elif word_count > 2000:
            token_efficiency = max(15, 100 - ((word_count - 2000) // 40))
            recs.append("Prompt is extremely long; trim redundant context to reduce cost.")
        elif word_count > 800:
            token_efficiency = max(60, 100 - ((word_count - 800) // 30))
            recs.append("Prompt is long; consider condensing repeated instructions.")

        if re.search(r"\b(please|kindly|thank you|thanks in advance)\b", text_lower):
            token_efficiency = max(0, token_efficiency - 5)
            recs.append("Remove conversational fillers ('please', 'thank you') to save tokens.")

        avg_word_len = char_count / max(1, word_count)
        if avg_word_len < 3.0:
            token_efficiency = min(token_efficiency, 72)
            recs.append("Low character density may indicate token fragmentation (e.g., raw symbols).")
        elif avg_word_len > 14:
            token_efficiency = min(token_efficiency, 80)
            recs.append("Very long average word length; consider spacing large blocks of code/data.")
        else:
            recs.append("Good information density — optimal tokenization expected.")

        # ── 2. Cacheability ────────────────────────────────────────────────────
        cacheability = 100
        volatiles_found = [kw for kw in self.VOLATILE_KEYWORDS if kw in text_lower]
        if volatiles_found:
            cacheability -= min(100, len(volatiles_found) * 20)
            cacheability = max(0, cacheability)
            recs.append(
                f"Volatile terms found ({', '.join(volatiles_found[:3])}{'...' if len(volatiles_found) > 3 else ''}) "
                "— remove time-sensitive references to improve cache hit rate."
            )
        else:
            recs.append("No volatile references detected — this prompt is highly cacheable.")

        # ── 3. Routing Friendliness ────────────────────────────────────────────
        routing_friendly = 45
        friendly_found = [kw for kw in self.ROUTING_FRIENDLY_KEYWORDS if kw in text_lower]
        if friendly_found:
            routing_friendly = min(100, routing_friendly + len(friendly_found) * 20)
            recs.append(
                f"Clear action verbs detected ({', '.join(friendly_found[:3])}) "
                "— optimal for cheap-tier routing."
            )
        else:
            recs.append(
                "Consider starting with a clear action verb (e.g., 'Extract', 'Summarize', 'List') "
                "for optimal cheap-tier routing."
            )

        # ── 4. Ambiguity Score (100 = perfectly clear) ─────────────────────────
        ambiguity = 100
        ambiguous_found = [kw for kw in self.AMBIGUITY_SIGNALS if kw in text_lower]
        # Penalize each ambiguous hedge word
        ambiguity -= min(80, len(ambiguous_found) * 15)
        ambiguity = max(10, ambiguity)

        # Missing output format specification is a soft ambiguity signal
        has_format_spec = bool(re.search(
            r"\b(json|yaml|markdown|bullet|table|numbered|plain text|html|xml|csv)\b", text_lower
        ))
        if not has_format_spec and word_count > 20:
            ambiguity = max(10, ambiguity - 10)
            recs.append("Specify output format (e.g., 'Return as JSON') to reduce model uncertainty.")

        # Contradictory instructions = hard ambiguity
        contradiction_pairs = [
            (r"\bbrief\b", r"\bcomprehensive\b"),
            (r"\bsimple\b", r"\bdetailed\b"),
            (r"\bshort\b", r"\bexhaustive\b"),
        ]
        for pat_a, pat_b in contradiction_pairs:
            if re.search(pat_a, text_lower) and re.search(pat_b, text_lower):
                ambiguity = max(10, ambiguity - 25)
                recs.append(
                    "Contradictory instructions detected (e.g., 'brief' + 'comprehensive') "
                    "— models may produce inconsistent results."
                )
                break

        if ambiguous_found:
            recs.append(
                f"Vague hedge words found ({', '.join(ambiguous_found[:3])}{'...' if len(ambiguous_found) > 3 else ''}) "
                "— replace with specific constraints."
            )
        elif ambiguity >= 90:
            recs.append("Prompt is clear and specific — low ambiguity risk.")

        # ── 5. Escalation Probability (100 = very unlikely to escalate) ─────────
        escalation_risk = 0   # raw escalation score: higher = more likely to need expensive model
        esc_signals_found = [kw for kw in self.ESCALATION_SIGNALS if kw in text_lower]
        escalation_risk += len(esc_signals_found) * 20

        # Long prompts are correlated with complex tasks
        if word_count > 500:
            escalation_risk += 20
        if word_count > 1200:
            escalation_risk += 15

        # Code generation / deep reasoning patterns
        if re.search(r"```|def |class |function |import |#include", text_norm):
            escalation_risk += 15
        if re.search(r"\b(prove|derive|reason through|multi-step|chain of thought)\b", text_lower):
            escalation_risk += 20

        escalation_risk = min(100, escalation_risk)
        escalation_prob_score = max(0, 100 - escalation_risk)

        if esc_signals_found:
            recs.append(
                f"High-complexity signals detected ({', '.join(esc_signals_found[:2])}{'...' if len(esc_signals_found) > 2 else ''}) "
                "— this prompt is likely to trigger premium model escalation."
            )
        elif escalation_prob_score >= 80:
            recs.append("Prompt complexity is low — cheap-tier model can likely handle this well.")

        # ── Composite Score (weighted average) ─────────────────────────────────
        overall = int(
            self._W["token"]      * token_efficiency
            + self._W["cache"]    * cacheability
            + self._W["routing"]  * routing_friendly
            + self._W["ambiguity"]   * ambiguity
            + self._W["escalation"]  * escalation_prob_score
        )

        # Deduplicate recommendations while preserving order
        seen: set = set()
        unique_recs: List[str] = []
        for r in recs:
            if r not in seen:
                seen.add(r)
                unique_recs.append(r)

        return PromptEfficiencyResult(
            overall_score=overall,
            token_efficiency_score=int(token_efficiency),
            cacheability_score=int(cacheability),
            routing_friendliness_score=int(routing_friendly),
            ambiguity_score=int(ambiguity),
            escalation_probability_score=int(escalation_prob_score),
            recommendations=unique_recs,
        )


# ── Singleton ──────────────────────────────────────────────────────────────────
_optimizer_instance: Optional[PromptOptimizer] = None


def get_prompt_optimizer() -> PromptOptimizer:
    global _optimizer_instance
    if _optimizer_instance is None:
        _optimizer_instance = PromptOptimizer()
    return _optimizer_instance
