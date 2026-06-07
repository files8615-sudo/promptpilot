"""
services/routing/prompt_intent.py
───────────────────────────────────
Prompt Intent Classifier — Zero-Latency Heuristic Engine

Classifies a prompt into a semantic intent category so that the routing
engine can leverage provider specialisation (e.g. Anthropic for coding,
Gemini for long-context extraction) rather than falling back to raw
complexity scoring alone.

Design:
  • Synchronous, regex/keyword-based — sub-millisecond hot-path safe
  • Returns a PromptIntentResult with the top intent and a confidence score
  • Falls back to GENERAL for ambiguous prompts
  • Provider specialisation bias table maps (intent, tier) → multiplier

Intent Categories
─────────────────
  CODING            → code generation, debugging, refactoring, tests
  EXTRACTION        → pull specific data from text / documents / JSON
  SUMMARIZATION     → condense or abstract content
  REASONING         → multi-step logic, math, analysis, comparison
  CONVERSATION      → chat, Q&A, short social exchanges
  PLANNING          → roadmaps, task lists, project breakdowns
  SEARCH_AUG        → research, fact-finding, web-search augmentation
  JSON_GENERATION   → structured output, schema generation, API payloads
  LONG_FORM         → essays, reports, articles, detailed explanations
  GENERAL           → fallback for ambiguous prompts
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional, Tuple


class PromptIntent(str, Enum):
    CODING          = "coding"
    EXTRACTION      = "extraction"
    SUMMARIZATION   = "summarization"
    REASONING       = "reasoning"
    CONVERSATION    = "conversation"
    PLANNING        = "planning"
    SEARCH_AUG      = "search_augmentation"
    JSON_GENERATION = "json_generation"
    LONG_FORM       = "long_form_writing"
    GENERAL         = "general"


@dataclass
class PromptIntentResult:
    intent:        PromptIntent
    confidence:    float        # 0.0 – 1.0
    matched_rules: List[str]   # which signal rules fired (for explainability)
    token_estimate: int         # approximate word count

    def to_dict(self) -> dict:
        return {
            "intent":        self.intent.value,
            "confidence":    round(self.confidence, 3),
            "matched_rules": self.matched_rules,
            "token_estimate": self.token_estimate,
        }


# ── Heuristic Rule Table ───────────────────────────────────────────────────────
# Each rule: (intent, regex_pattern_OR_keyword_set, weight)
# Multiple rules can fire; highest accumulated weight wins.

_RULES: List[Tuple[PromptIntent, re.Pattern, float]] = []

def _r(intent: PromptIntent, pattern: str, weight: float) -> None:
    _RULES.append((intent, re.compile(pattern, re.IGNORECASE | re.DOTALL), weight))

# CODING
_r(PromptIntent.CODING, r"\b(write|implement|create|build|fix|debug|refactor|optimize)\b.{0,40}\b(function|class|method|script|api|endpoint|module|component|test)\b", 0.9)
_r(PromptIntent.CODING, r"\b(def |class |import |from |const |let |var |function |fn |async def |#include |pub fn )", 0.8)
_r(PromptIntent.CODING, r"\b(bug|error|exception|traceback|stacktrace|linter|unittest|pytest|jest|mocha)\b", 0.7)
_r(PromptIntent.CODING, r"```[a-z]{1,20}", 0.7)
_r(PromptIntent.CODING, r"\b(sql|bash|shell|powershell|dockerfile|yaml|terraform|regex)\b.{0,20}(write|generate|fix|create)", 0.6)

# EXTRACTION
_r(PromptIntent.EXTRACTION, r"\b(extract|pull out|find all|identify|list all|get all|retrieve|scrape)\b.{0,60}\b(from|in|within|across)\b", 0.9)
_r(PromptIntent.EXTRACTION, r"\b(extract|parse)\b.{0,30}\b(names?|emails?|dates?|numbers?|entities|fields?|values?|keys?)\b", 0.85)
_r(PromptIntent.EXTRACTION, r"\bgiven (this|the) (text|document|content|data|passage|article)\b.{0,50}(extract|find|list|identify)", 0.80)

# SUMMARIZATION
_r(PromptIntent.SUMMARIZATION, r"\b(summarize|summarise|tldr|tl;dr|condense|abstract|brief|synopsis|overview|digest)\b", 0.9)
_r(PromptIntent.SUMMARIZATION, r"\bin (one|1|two|2|three|3) (sentence|paragraph|bullet|line)", 0.75)
_r(PromptIntent.SUMMARIZATION, r"\bkey (points?|takeaways?|highlights?|insights?)\b", 0.70)

# REASONING
_r(PromptIntent.REASONING, r"\b(reason|analyse|analyze|compare|evaluate|assess|contrast|pros? and cons?|trade.?off|explain why|step.by.step|think through)\b", 0.85)
_r(PromptIntent.REASONING, r"\b(if|given that|assuming|suppose|hypothetically|what would happen if|calculate|solve|proof|prove)\b.{0,60}\b(then|result|outcome|solution)\b", 0.80)
_r(PromptIntent.REASONING, r"\b(math|equation|formula|algebra|calculus|statistics|probability)\b", 0.75)

# CONVERSATION
_r(PromptIntent.CONVERSATION, r"^(hi|hello|hey|what'?s up|how are you|good morning|good evening|thanks|thank you|sure|okay|got it|cool|nice|great)[\s!.,?]*$", 0.95)
_r(PromptIntent.CONVERSATION, r"\b(tell me about yourself|who are you|what can you do|what are you|chat|talk)\b", 0.75)
_r(PromptIntent.CONVERSATION, r"^.{1,80}[?]$", 0.30)  # short questions — weak conversational signal

# PLANNING
_r(PromptIntent.PLANNING, r"\b(plan|roadmap|strategy|timeline|milestone|sprint|project|breakdown|schedule|steps? to|how to approach|outline)\b", 0.85)
_r(PromptIntent.PLANNING, r"\b(create|make|build|design)\b.{0,30}\b(plan|roadmap|checklist|agenda|schedule|workflow)\b", 0.80)

# SEARCH AUGMENTATION
_r(PromptIntent.SEARCH_AUG, r"\b(research|latest|current|recent|news|find out|look up|search for|what is.{0,20}(2024|2025)|who is|where is)\b", 0.80)
_r(PromptIntent.SEARCH_AUG, r"\b(fact.?check|verify|source|citation|reference|according to|based on recent)\b", 0.75)

# JSON GENERATION
_r(PromptIntent.JSON_GENERATION, r"\b(generate|return|output|produce|create|format).{0,30}(json|xml|yaml|csv|structured|schema|payload|object|array)\b", 0.90)
_r(PromptIntent.JSON_GENERATION, r"\bjson (schema|object|response|output|format|structure)\b", 0.85)
_r(PromptIntent.JSON_GENERATION, r"\{\s*[\"']?\w+[\"']?\s*:", 0.70)  # detects JSON-like structure in prompt

# LONG-FORM
_r(PromptIntent.LONG_FORM, r"\b(write|draft|compose|author|create).{0,30}(essay|article|report|blog|guide|documentation|whitepaper|thesis|proposal|letter|email)\b", 0.90)
_r(PromptIntent.LONG_FORM, r"\b(in (detail|depth|length)|comprehensive|thorough|elaborate|extensive|at least \d{3,} words?)\b", 0.75)


# ── Provider Specialisation Bias Table ────────────────────────────────────────
# Maps (provider_id, PromptIntent) → weight multiplier (applied after base calc)
# Values > 1.0 boost the provider for this intent; < 1.0 suppress it.

PROVIDER_INTENT_BIAS: Dict[Tuple[str, PromptIntent], float] = {
    # Coding — Anthropic claude & OpenAI lead
    ("anthropic", PromptIntent.CODING):       1.25,
    ("openai",    PromptIntent.CODING):       1.20,
    ("gemini",    PromptIntent.CODING):       1.05,
    ("groq",      PromptIntent.CODING):       0.75,

    # Extraction — Gemini excels at long-context tasks
    ("gemini",    PromptIntent.EXTRACTION):   1.30,
    ("anthropic", PromptIntent.EXTRACTION):   1.10,
    ("openai",    PromptIntent.EXTRACTION):   1.05,
    ("groq",      PromptIntent.EXTRACTION):   0.70,

    # Summarization — fast models win
    ("groq",      PromptIntent.SUMMARIZATION): 1.20,
    ("gemini",    PromptIntent.SUMMARIZATION): 1.10,
    ("openai",    PromptIntent.SUMMARIZATION): 1.00,
    ("anthropic", PromptIntent.SUMMARIZATION): 1.00,

    # Reasoning — top-tier models
    ("anthropic", PromptIntent.REASONING):    1.30,
    ("openai",    PromptIntent.REASONING):    1.20,
    ("gemini",    PromptIntent.REASONING):    1.10,
    ("groq",      PromptIntent.REASONING):    0.65,

    # Conversation — speed matters, cheap is fine
    ("groq",      PromptIntent.CONVERSATION): 1.30,
    ("gemini",    PromptIntent.CONVERSATION): 1.10,
    ("openai",    PromptIntent.CONVERSATION): 0.90,
    ("anthropic", PromptIntent.CONVERSATION): 0.80,

    # Planning — balanced
    ("anthropic", PromptIntent.PLANNING):     1.20,
    ("openai",    PromptIntent.PLANNING):     1.10,

    # JSON Generation — OpenAI function-calling is strong
    ("openai",    PromptIntent.JSON_GENERATION): 1.30,
    ("anthropic", PromptIntent.JSON_GENERATION): 1.20,
    ("gemini",    PromptIntent.JSON_GENERATION): 1.05,
    ("groq",      PromptIntent.JSON_GENERATION): 0.70,

    # Long-form — Anthropic quality
    ("anthropic", PromptIntent.LONG_FORM):    1.35,
    ("openai",    PromptIntent.LONG_FORM):    1.15,
    ("gemini",    PromptIntent.LONG_FORM):    1.10,
    ("groq",      PromptIntent.LONG_FORM):    0.60,
}


def get_specialization_bias(provider_id: str, intent: PromptIntent) -> float:
    """Return the routing weight multiplier for a (provider, intent) pair. Defaults to 1.0."""
    return PROVIDER_INTENT_BIAS.get((provider_id.lower(), intent), 1.0)


# ── Classifier ────────────────────────────────────────────────────────────────

class PromptIntentClassifier:
    """Zero-latency heuristic prompt intent classifier."""

    def classify(self, text: str) -> PromptIntentResult:
        if not text or not text.strip():
            return PromptIntentResult(
                intent=PromptIntent.GENERAL,
                confidence=0.0,
                matched_rules=[],
                token_estimate=0,
            )

        text = text.strip()
        word_count = len(text.split())

        # Accumulate scores per intent
        scores: Dict[PromptIntent, float] = {}
        matched_rules: Dict[PromptIntent, List[str]] = {}

        for (intent, pattern, weight) in _RULES:
            if pattern.search(text):
                scores[intent] = scores.get(intent, 0.0) + weight
                matched_rules.setdefault(intent, []).append(pattern.pattern[:60])

        if not scores:
            return PromptIntentResult(
                intent=PromptIntent.GENERAL,
                confidence=0.30,
                matched_rules=[],
                token_estimate=word_count,
            )

        # Pick winner
        best_intent = max(scores, key=lambda k: scores[k])
        raw_score   = scores[best_intent]

        # Normalise confidence: cap at 1.0, use 0.5 as neutral
        confidence  = min(1.0, raw_score / 2.0)

        return PromptIntentResult(
            intent=best_intent,
            confidence=round(confidence, 3),
            matched_rules=matched_rules.get(best_intent, []),
            token_estimate=word_count,
        )


# ── Singleton ─────────────────────────────────────────────────────────────────
_classifier: Optional[PromptIntentClassifier] = None

def get_intent_classifier() -> PromptIntentClassifier:
    global _classifier
    if _classifier is None:
        _classifier = PromptIntentClassifier()
    return _classifier
