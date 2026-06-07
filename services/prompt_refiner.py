"""
services/prompt_refiner.py -- PromptRefiner with Redis Cache + CoT Guard

Changes from v1:
  - Redis cache: identical prompts skip refinement (SHA-256 key, 1h TTL)
  - CoT/emphasis guard: lines starting with IMPORTANT/NOTE/WARNING/Step N
    are exempt from redundancy compression
"""
from __future__ import annotations
import asyncio, hashlib, json, logging, re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Lines matching these prefixes are exempt from deduplication
_COT_EXEMPT_RE = re.compile(
    r"^(?:IMPORTANT|NOTE|WARNING|CRITICAL|CAUTION|REMEMBER|Step\s+\d|STEP\s+\d)",
    re.IGNORECASE,
)

_CACHE_TTL = 3600  # 1 hour
_CACHE_PREFIX = "refiner:v2:"


def _get_cache_redis():
    try:
        from shared_state import get_cache_redis_client
        return get_cache_redis_client()
    except Exception:
        return None


@dataclass
class RefinementResult:
    refined_prompt: str
    applied_changes: List[str]
    original_token_estimate: int
    refined_token_estimate: int
    reduction_pct: float
    cache_hit: bool = False


class PromptRefiner:
    MIN_CONTEXT_WORDS = 10
    REDUNDANCY_SIMILARITY_THRESHOLD = 0.82

    def __init__(self):
        self._word_re = re.compile(r"\b\w+\b")

    # ── Cache key ─────────────────────────────────────────────────────────
    def _cache_key(self, prompt: str, analysis: Optional[Any]) -> str:
        domain = getattr(analysis, "domain", "general") or "general"
        task = getattr(analysis, "task_type", "general") or "general"
        raw = f"{prompt}|{domain}|{task}"
        digest = hashlib.sha256(raw.encode()).hexdigest()[:16]
        return f"{_CACHE_PREFIX}{digest}"

    async def _get_cached(self, key: str) -> Optional[RefinementResult]:
        redis = _get_cache_redis()
        if not redis:
            return None
        try:
            raw = await asyncio.wait_for(redis.get(key), timeout=0.3)
            if raw:
                data = json.loads(raw if isinstance(raw, str) else raw.decode())
                return RefinementResult(cache_hit=True, **data)
        except Exception:
            pass
        return None

    async def _set_cached(self, key: str, result: RefinementResult) -> None:
        redis = _get_cache_redis()
        if not redis:
            return
        try:
            data = {
                "refined_prompt": result.refined_prompt,
                "applied_changes": result.applied_changes,
                "original_token_estimate": result.original_token_estimate,
                "refined_token_estimate": result.refined_token_estimate,
                "reduction_pct": result.reduction_pct,
            }
            await asyncio.wait_for(
                redis.set(key, json.dumps(data), ex=_CACHE_TTL), timeout=0.3)
        except Exception as e:
            logger.debug("refiner cache set failed: %s", e)

    # ── Public API ────────────────────────────────────────────────────────
    async def refine(
        self,
        current_prompt: str,
        issues: List[str],
        improvements: List[str],
        analysis: Optional[Any] = None,
    ) -> RefinementResult:
        # Check cache first
        cache_key = self._cache_key(current_prompt, analysis)
        cached = await self._get_cached(cache_key)
        if cached:
            logger.debug("PromptRefiner: cache HIT key=%s", cache_key[-12:])
            return cached

        original_tokens = self._token_estimate(current_prompt)
        prompt = current_prompt
        applied: List[str] = []
        issue_text = " ".join(issues + improvements).lower()

        # Step 1 -- Context injection
        if self._needs_context_injection(prompt, issue_text, analysis):
            prompt, change = self._inject_context(prompt, analysis)
            if change:
                applied.append(change)

        # Step 2 -- Vagueness rewrite
        prompt, vague_changes = self._rewrite_vague_instructions(prompt, issue_text)
        applied.extend(vague_changes)

        # Step 3 -- Output schema enforcement
        if self._needs_output_schema(prompt, issue_text):
            prompt, change = self._inject_output_schema(prompt, analysis)
            if change:
                applied.append(change)

        # Step 4 -- Constraint strengthening
        prompt, constraint_changes = self._strengthen_constraints(prompt, issue_text)
        applied.extend(constraint_changes)

        # Step 5 -- Redundancy compression (with CoT guard)
        prompt, compression_changes = self._compress_redundancy(prompt)
        applied.extend(compression_changes)

        refined_tokens = self._token_estimate(prompt)
        reduction = max(0.0, (original_tokens - refined_tokens) / max(original_tokens, 1) * 100)

        if applied:
            logger.info("PromptRefiner: %d changes | %d->%d tokens (%.1f%% reduction)",
                        len(applied), original_tokens, refined_tokens, reduction)

        result = RefinementResult(
            refined_prompt=prompt.strip(),
            applied_changes=applied,
            original_token_estimate=original_tokens,
            refined_token_estimate=refined_tokens,
            reduction_pct=round(reduction, 2),
        )

        # Cache the result for future identical prompts
        await self._set_cached(cache_key, result)
        return result

    # ── Rule 1 -- Context Injection ────────────────────────────────────────
    def _needs_context_injection(self, prompt, issue_text, analysis):
        word_count = len(self._word_re.findall(prompt))
        has_issue = any(k in issue_text for k in ["missing context", "no context", "context missing"])
        missing = getattr(analysis, "missing_fields", [])
        return word_count < self.MIN_CONTEXT_WORDS or has_issue or len(missing) > 2

    def _inject_context(self, prompt, analysis):
        task = getattr(analysis, "task_type", "general") or "general"
        domain = getattr(analysis, "domain", "general") or "general"
        missing = getattr(analysis, "missing_fields", []) or []
        goal = getattr(analysis, "normalized_goal", "")
        block = f"\n\n[CONTEXT BLOCK -- auto-injected]\n- Domain: {domain}\n- Task type: {task}\n"
        if goal:
            block += f"- Objective: {goal[:120]}\n"
        if missing:
            block += f"- Clarifications needed: {', '.join(missing[:5])}\n"
        return block.rstrip() + "\n\n" + prompt, f"Injected context (domain={domain}, task={task})"

    # ── Rule 2 -- Vagueness Rewrite ────────────────────────────────────────
    def _rewrite_vague_instructions(self, prompt, issue_text):
        changes = []
        rewrites = [
            (r"\bhelp me with\b", "provide a detailed, step-by-step explanation of",
             "Replaced 'help me with' with specific instruction"),
            (r"\bsomething\b(?!\s+like|\s+that|\s+which)", "a specific, concrete solution",
             "Replaced 'something' with concrete term"),
            (r"\bdo\s+(?:it|this|that)\b", "execute the following steps",
             "Replaced ambiguous pronoun reference"),
            (r"\bkind\s+of\b|\bsort\s+of\b", "exactly", "Replaced hedging language"),
            (r"\ba\s+bit\b", "measurably", "Replaced vague quantifier"),
        ]
        for pat, repl, desc in rewrites:
            new, n = re.subn(pat, repl, prompt, flags=re.I)
            if n:
                prompt = new
                changes.append(f"{desc} ({n}x)")
        return prompt, changes

    # ── Rule 3 -- Output Schema ────────────────────────────────────────────
    def _needs_output_schema(self, prompt, issue_text):
        schema_kw = ["format:", "output format", "return:", "respond with", "json", "markdown"]
        has = any(kw in prompt.lower() for kw in schema_kw)
        needs = any(k in issue_text for k in ["format", "schema", "output", "structure"])
        return not has and needs

    def _inject_output_schema(self, prompt, analysis):
        fmt = getattr(analysis, "output_format", "") or "structured text"
        block = (f"\n\nOUTPUT FORMAT CONTRACT:\n- Respond in {fmt}.\n"
                 f"- Lead with a concise summary (≤2 sentences).\n"
                 f"- Follow with structured detail using numbered steps or bullets.\n"
                 f"- End with a concrete next action.\n")
        return prompt + block, f"Injected output schema (format={fmt})"

    # ── Rule 4 -- Constraint Strengthening ─────────────────────────────────
    def _strengthen_constraints(self, prompt, issue_text):
        changes = []
        rewrites = [
            (r"\bif\s+possible\b", "must", "Replaced 'if possible' with 'must'"),
            (r"\btry\s+to\b", "ensure you", "Replaced 'try to' with 'ensure you'"),
            (r"\bmaybe\s+include\b", "always include", "Replaced 'maybe include'"),
            (r"\bcan\s+you\b", "you must", "Replaced 'can you' with directive"),
            (r"\bcould\s+you\b", "you must", "Replaced 'could you' with directive"),
            (r"\bjust\s+(?=\w)", "", "Removed filler 'just'"),
        ]
        for pat, repl, desc in rewrites:
            new, n = re.subn(pat, repl, prompt, flags=re.I)
            if n:
                prompt = new
                changes.append(f"{desc} ({n}x)")
        return prompt, changes

    # ── Rule 5 -- Redundancy Compression (with CoT Guard) ──────────────────
    def _compress_redundancy(self, prompt):
        lines = [ln.strip() for ln in prompt.splitlines()]
        seen: List[str] = []
        out: List[str] = []
        removed = 0

        for line in lines:
            if not line:
                out.append(line)
                continue
            # CoT / emphasis guard: never remove lines starting with
            # IMPORTANT, NOTE, WARNING, CRITICAL, CAUTION, REMEMBER, Step N
            if _COT_EXEMPT_RE.match(line):
                out.append(line)
                norm = self._normalize(line)
                if norm:
                    seen.append(norm)
                continue

            norm = self._normalize(line)
            if not norm:
                out.append(line)
                continue
            is_dup = any(self._jaccard(norm, prev) >= self.REDUNDANCY_SIMILARITY_THRESHOLD
                         for prev in seen)
            if is_dup:
                removed += 1
                continue
            out.append(line)
            seen.append(norm)

        changes = []
        if removed:
            changes.append(f"Compressed {removed} redundant line(s) via deduplication")
        return "\n".join(out), changes

    # ── Helpers ───────────────────────────────────────────────────────────
    def _normalize(self, line):
        n = re.sub(r"^[-**>\d]+[\.\):]?\s*", "", line.lower())
        n = re.sub(r"[^a-z0-9 ]", " ", n)
        return " ".join(n.split())

    def _jaccard(self, a, b):
        sa, sb = set(a.split()), set(b.split())
        if not sa or not sb:
            return 0.0
        return len(sa & sb) / max(len(sa | sb), 1)

    def _token_estimate(self, text):
        return max(1, len(text) // 4)


_refiner_instance: Optional[PromptRefiner] = None

def get_prompt_refiner() -> PromptRefiner:
    global _refiner_instance
    if _refiner_instance is None:
        _refiner_instance = PromptRefiner()
    return _refiner_instance
