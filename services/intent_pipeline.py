"""
Intent Pipeline — Phase 1 (Omni-Channel Architecture)

Parses raw client payloads from ANY client surface (VS Code Extension,
Browser Extension, Web Frontend) into a normalized IntentPayload that the
AIRoutingEconomicsEngine can act on.

Responsibility:
  - Extract user intent (question, refactor, debug, explain, generate …)
  - Estimate complexity (drives tier selection in routing engine)
  - Surface entity signals (file paths, error messages, stack traces)
  - Produce a clean, client-agnostic RoutingRequest for the engine

This module is intentionally synchronous (<2 ms on CPU) so it runs inline
inside every API request handler without blocking the event loop.
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


# ── Intent taxonomy ───────────────────────────────────────────────────────────

class IntentCategory(str, Enum):
    EXPLAIN    = "explain"       # "What does this do?"
    DEBUG      = "debug"         # "Why is this failing?"
    REFACTOR   = "refactor"      # "Clean this up / extract a function"
    GENERATE   = "generate"      # "Write a test / scaffold a component"
    REVIEW     = "review"        # "Review this PR / check for issues"
    SEARCH     = "search"        # "Find all usages of X"
    QUESTION   = "question"      # General factual / lookup question
    AGENT_TASK = "agent_task"    # Multi-step autonomous task
    UNKNOWN    = "unknown"


# ── Signals extracted from payload ───────────────────────────────────────────

@dataclass
class IntentSignals:
    category:          IntentCategory
    complexity_score:  float                  # 0.0 – 1.0
    has_stack_trace:   bool   = False
    has_code_block:    bool   = False
    has_file_paths:    bool   = False
    is_multi_step:     bool   = False         # contains "and then", "after that" etc.
    estimated_tokens:  int    = 0
    entities:          List[str] = field(default_factory=list)  # symbols / file names
    source_client:     str    = "unknown"     # "vscode" | "browser" | "web"


# ── Normalised output sent to routing engine ──────────────────────────────────

@dataclass
class IntentPayload:
    request_id:        str
    user_id:           str
    org_id:            Optional[str]
    plan_code:         str
    raw_input:         str
    mode:              str                    # maps to RoutingRequest.mode
    signals:           IntentSignals
    workspace_files:   List[str] = field(default_factory=list)
    bypass_cache:      bool = False
    ts:                float = field(default_factory=time.time)


# ── Keyword tables ────────────────────────────────────────────────────────────

_INTENT_KEYWORDS: Dict[IntentCategory, List[str]] = {
    IntentCategory.EXPLAIN:    ["explain", "what does", "how does", "describe", "tell me about"],
    IntentCategory.DEBUG:      ["error", "bug", "fail", "exception", "traceback", "why is", "not working", "broken"],
    IntentCategory.REFACTOR:   ["refactor", "clean", "simplify", "extract", "rename", "reorganise", "optimize"],
    IntentCategory.GENERATE:   ["write", "generate", "create", "scaffold", "add", "implement", "build"],
    IntentCategory.REVIEW:     ["review", "check", "audit", "analyse", "find issues", "what's wrong"],
    IntentCategory.SEARCH:     ["find", "search", "where", "list all", "show me"],
    IntentCategory.AGENT_TASK: ["and then", "after that", "next", "finally", "step by step", "all files", "entire"],
}

_STACK_TRACE_PATTERNS = [
    r"Traceback \(most recent",
    r"at \w+\.\w+\(",
    r"Error: .+\n",
    r"^\s+File \"",
]

_CODE_BLOCK_RE = re.compile(r"```[\s\S]+?```|`[^`]+`", re.MULTILINE)
_FILE_PATH_RE  = re.compile(r"[\w/\\.-]+\.(py|ts|js|tsx|jsx|go|rs|java|yaml|yml|json|md)\b")

# Approximate tokens: ~4 characters per token
_CHARS_PER_TOKEN = 4


# ── Main classifier ───────────────────────────────────────────────────────────

class IntentPipeline:
    """
    Classifies and enriches any inbound payload in < 2 ms (no I/O).

    Usage::

        from services.intent_pipeline import IntentPipeline
        pipeline = IntentPipeline()
        payload  = pipeline.classify(
            raw_input="Why is auth.ts throwing a 401?",
            user_id="usr_abc",
            plan_code="pro",
            source_client="vscode",
        )
        # payload.mode, payload.signals.complexity_score etc. ready for routing
    """

    def classify(
        self,
        raw_input:       str,
        user_id:         str,
        plan_code:       str,
        org_id:          Optional[str] = None,
        workspace_files: Optional[List[str]] = None,
        bypass_cache:    bool = False,
        source_client:   str = "unknown",
        request_id:      Optional[str] = None,
    ) -> IntentPayload:
        t0 = time.monotonic()
        rid = request_id or str(uuid.uuid4())
        lower = raw_input.lower()

        # ── 1. Intent category ────────────────────────────────────────────────
        category = self._classify_intent(lower)

        # ── 2. Structural signals ─────────────────────────────────────────────
        has_stack  = self._has_stack_trace(raw_input)
        has_code   = bool(_CODE_BLOCK_RE.search(raw_input))
        file_paths = _FILE_PATH_RE.findall(raw_input)
        has_files  = bool(file_paths) or bool(workspace_files)
        is_multi   = any(kw in lower for kw in _INTENT_KEYWORDS[IntentCategory.AGENT_TASK])

        # ── 3. Complexity score (0.0 – 1.0) ──────────────────────────────────
        score = self._compute_complexity(
            category, has_stack, has_code, has_files, is_multi, raw_input
        )

        # ── 4. Token estimate ─────────────────────────────────────────────────
        est_tokens = max(1, len(raw_input) // _CHARS_PER_TOKEN)
        if workspace_files:
            # Rough overhead per included file path in context
            est_tokens += len(workspace_files) * 20

        # ── 5. Routing mode ───────────────────────────────────────────────────
        mode = self._derive_mode(category, is_multi, score)

        signals = IntentSignals(
            category=category,
            complexity_score=round(score, 3),
            has_stack_trace=has_stack,
            has_code_block=has_code,
            has_file_paths=has_files,
            is_multi_step=is_multi,
            estimated_tokens=est_tokens,
            entities=list(set(file_paths[:10])),   # cap to 10 unique entity refs
            source_client=source_client,
        )

        payload = IntentPayload(
            request_id=rid,
            user_id=user_id,
            org_id=org_id,
            plan_code=plan_code,
            raw_input=raw_input,
            mode=mode,
            signals=signals,
            workspace_files=workspace_files or [],
            bypass_cache=bypass_cache,
        )

        logger.debug(
            "intent_pipeline rid=%s category=%s score=%.2f mode=%s dt_us=%.0f",
            rid, category, score, mode, (time.monotonic() - t0) * 1e6,
        )
        return payload

    # ── Private helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _classify_intent(lower: str) -> IntentCategory:
        """Priority-ordered keyword scan — first match wins."""
        for category in [
            IntentCategory.AGENT_TASK,
            IntentCategory.DEBUG,
            IntentCategory.REFACTOR,
            IntentCategory.GENERATE,
            IntentCategory.REVIEW,
            IntentCategory.SEARCH,
            IntentCategory.EXPLAIN,
            IntentCategory.QUESTION,
        ]:
            if any(kw in lower for kw in _INTENT_KEYWORDS.get(category, [])):
                return category
        return IntentCategory.UNKNOWN

    @staticmethod
    def _has_stack_trace(text: str) -> bool:
        return any(re.search(pat, text, re.MULTILINE) for pat in _STACK_TRACE_PATTERNS)

    @staticmethod
    def _compute_complexity(
        category: IntentCategory,
        has_stack: bool,
        has_code: bool,
        has_files: bool,
        is_multi: bool,
        raw_input: str,
    ) -> float:
        """
        Heuristic complexity score 0.0 – 1.0.
        Drives tier selection: <0.25 → cheap, 0.25–0.70 → mid, >0.70 → high.
        """
        base: Dict[IntentCategory, float] = {
            IntentCategory.EXPLAIN:    0.20,
            IntentCategory.QUESTION:   0.15,
            IntentCategory.SEARCH:     0.20,
            IntentCategory.DEBUG:      0.55,
            IntentCategory.REVIEW:     0.60,
            IntentCategory.REFACTOR:   0.65,
            IntentCategory.GENERATE:   0.50,
            IntentCategory.AGENT_TASK: 0.80,
            IntentCategory.UNKNOWN:    0.30,
        }
        score = base.get(category, 0.30)

        # Structural adjustments
        if has_stack:  score = min(1.0, score + 0.15)
        if has_code:   score = min(1.0, score + 0.10)
        if has_files:  score = min(1.0, score + 0.05)
        if is_multi:   score = min(1.0, score + 0.20)

        # Length penalty — very long inputs are harder
        length_factor = min(0.15, len(raw_input) / 10_000)
        score = min(1.0, score + length_factor)

        return score

    @staticmethod
    def _derive_mode(category: IntentCategory, is_multi: bool, score: float) -> str:
        """Map intent to a routing mode string consumed by the routing engine."""
        if is_multi or category == IntentCategory.AGENT_TASK:
            return "agent"
        if score > 0.70 or category in (IntentCategory.REVIEW, IntentCategory.REFACTOR):
            return "architect"
        if score < 0.25:
            return "fast"
        return "auto"


# ── Singleton accessor ────────────────────────────────────────────────────────

_pipeline: Optional[IntentPipeline] = None


def get_intent_pipeline() -> IntentPipeline:
    global _pipeline
    if _pipeline is None:
        _pipeline = IntentPipeline()
    return _pipeline


# ── Convenience: build a RoutingRequest directly from raw input ───────────────

def build_routing_request(
    raw_input:       str,
    user_id:         str,
    plan_code:       str,
    wallet_balance:  Decimal = Decimal("500"),
    monthly_spend_usd: float = 0.0,
    monthly_revenue_usd: float = 0.0,
    ltv_score:       float = 0.5,
    retention_prob:  float = 0.7,
    risk_score:      float = 0.0,
    cache_probability: float = 0.0,
    org_id:          Optional[str] = None,
    workspace_files: Optional[List[str]] = None,
    bypass_cache:    bool = False,
    source_client:   str = "unknown",
):
    """
    End-to-end helper: classify intent → produce a RoutingRequest for v2 engine.

    Usage::

        from services.intent_pipeline import build_routing_request
        from services.routing_economics import get_v2_engine
        req = build_routing_request("Explain the auth bug", user_id, plan_code)
        decision = get_v2_engine().decide(req)
    """
    from services.routing.engine import RoutingRequest

    pipeline = get_intent_pipeline()
    payload  = pipeline.classify(
        raw_input=raw_input,
        user_id=user_id,
        plan_code=plan_code,
        org_id=org_id,
        workspace_files=workspace_files,
        bypass_cache=bypass_cache,
        source_client=source_client,
    )
    return RoutingRequest(
        request_id=payload.request_id,
        user_id=payload.user_id,
        org_id=payload.org_id,
        plan_code=payload.plan_code,
        raw_input=payload.raw_input,
        mode=payload.mode,
        estimated_input_tokens=payload.signals.estimated_tokens,
        wallet_balance=wallet_balance,
        monthly_spend_usd=monthly_spend_usd,
        monthly_revenue_usd=monthly_revenue_usd,
        ltv_score=ltv_score,
        retention_prob=retention_prob,
        risk_score=risk_score,
        cache_probability=cache_probability,
    )
