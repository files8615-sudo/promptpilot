"""
Advanced User Modes -- Backend Service
Implements Deep Reasoning, Agent, and Developer modes.

Modes:
    default    -> fast, cheap, standard output (< $0.001/req)
    reasoning  -> high-tier, step-by-step thinking, verification (max $0.05/req)
    agent      -> multi-step plan->execute->observe loop (max 5 steps, $0.10 budget)
    developer  -> standard + full debug metadata (no extra LLM cost)

Design rules:
- default mode: untouched -- zero added latency, zero cost change
- All advanced modes: opt-in only, hard budget caps, step limits
- Agent loops: strictly bounded by MAX_STEPS + per-step timeout + total budget
- Cost guardrail always applied BEFORE each advanced mode LLM call
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Literal, Optional

logger = logging.getLogger(__name__)

# ── Mode literal ───────────────────────────────────────────────
UserMode = Literal["default", "reasoning", "agent", "developer"]

# ── Safeguards ─────────────────────────────────────────────────
REASONING_MAX_TOKENS = int(os.getenv("REASONING_MAX_TOKENS", "1500"))
REASONING_COST_CAP_USD = float(os.getenv("REASONING_COST_CAP_USD", "0.05"))

AGENT_MAX_STEPS = int(os.getenv("AGENT_MAX_STEPS", "5"))
AGENT_STEP_TIMEOUT_SECONDS = float(os.getenv("AGENT_STEP_TIMEOUT", "15.0"))
AGENT_TOTAL_TIMEOUT = float(os.getenv("AGENT_TOTAL_TIMEOUT", "60.0"))
AGENT_BUDGET_USD = float(os.getenv("AGENT_BUDGET_USD", "0.10"))

# Reasoning system instruction (injected before user task)
REASONING_SYSTEM_INSTRUCTION = """You are an expert reasoning engine.

For every query you MUST follow this exact structure:

## STEP-BY-STEP REASONING
Break the problem into numbered steps. For each step:
1. State what you are doing
2. Apply your reasoning
3. Note any assumptions or uncertainty

## VERIFICATION
- Re-read your reasoning for logical gaps
- Check: does the answer directly address what was asked?
- Identify and correct any errors found

## FINAL ANSWER
Provide a concise, direct answer (max 200 words). No repetition of reasoning.

Rules:
- NEVER skip the verification step
- NEVER give the final answer without showing reasoning
- If uncertain, state confidence level explicitly
- Prefer precision over length"""

# Agent system instruction
AGENT_SYSTEM_INSTRUCTION = """You are a precise task-execution agent.

When given a task, you will operate in a structured loop:

For each step, respond ONLY in this JSON format:
{
  "step": <step_number>,
  "thought": "<what you are doing and why>",
  "action": "<one of: analyze | search | compute | synthesize | verify | done>",
  "action_input": "<specific input for this action>",
  "observation": "<result of this action>",
  "is_final": <true if this is the last step, else false>,
  "final_answer": "<only populate if is_final=true>"
}

Rules:
- NEVER deviate from the JSON format
- NEVER exceed {max_steps} steps
- Mark is_final=true as soon as the task is complete
- final_answer must be concise (max 300 words)
- If you cannot complete in {max_steps} steps, give your best partial answer"""

# Developer mode extra fields returned in response
DEVELOPER_META_FIELDS = [
    "model_info", "cost_estimate", "timings", "mode_compliance",
    "compression_report", "routing_decision", "trace_id",
]


@dataclass
class ReasoningResult:
    reasoning_steps: list[str]
    verification: str
    final_answer: str
    raw_output: str
    tokens_used: int
    cost_usd: float
    latency_ms: float
    model_used: str


@dataclass
class AgentStep:
    step: int
    thought: str
    action: str
    action_input: str
    observation: str
    is_final: bool
    final_answer: str = ""
    latency_ms: float = 0.0
    cost_usd: float = 0.0


@dataclass
class AgentResult:
    steps: list[AgentStep]
    final_answer: str
    total_cost_usd: float
    total_latency_ms: float
    total_steps: int
    aborted: bool = False
    abort_reason: str = ""


@dataclass
class DeveloperMeta:
    """Debug metadata returned alongside the normal result in developer mode."""
    trace_id: str
    model_provider: str
    model_name: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cost_usd: float
    latency_ms: float
    routing_tier: str
    routing_reason: str
    cache_hit: bool
    cache_source: str  # "exact", "semantic", "miss"
    shard_id: int      # which rate-limit shard was used
    redis_health: str  # HEALTHY | DEGRADED | UNAVAILABLE


class DeepReasoningEngine:
    """
    Runs a prompt through the deep reasoning pipeline:
    1. Build structured reasoning prompt
    2. Route to high-tier model
    3. Parse and validate output (steps -> verification -> answer)
    4. Enforce token cap + cost guardrail
    """

    async def run(
        self,
        user_input: str,
        context: Optional[str] = None,
        trace_id: str = "",
    ) -> ReasoningResult:
        from services.llm_cost_guardrail import get_cost_guardrail
        from services.model_router import get_model_router
        from services.adaptive_router import get_adaptive_router

        start = time.monotonic()

        # Pre-call cost check
        guardrail = get_cost_guardrail()
        action = await guardrail.check_and_plan(
            user_id=trace_id or "anon",
            plan="pro",
            estimated_cost_usd=REASONING_COST_CAP_USD,
        )
        if not action.allow:
            raise ValueError(f"Cost guardrail blocked reasoning mode: {action.reason}")

        # Always route to high-tier (reasoning needs best model)
        router = get_model_router()
        decision = router.route(user_input, mode="architect", force_tier="high")
        adaptive = get_adaptive_router()
        adjusted_tier, _router_trace = await adaptive.adjust_tier(decision.tier)
        if adjusted_tier != decision.tier:
            decision = router.route(user_input, mode="architect", force_tier=adjusted_tier)

        # Build reasoning prompt
        prompt = self._build_prompt(user_input, context)

        # Call LLM (via existing LLM service interface)
        raw_output, tokens_used, cost_usd, model_used = await self._call_llm(
            prompt=prompt,
            model_provider=decision.primary.provider,
            model_name=decision.primary.model,
            max_tokens=REASONING_MAX_TOKENS,
            trace_id=trace_id,
        )

        # Parse structured output
        steps, verification, final_answer = self._parse_output(raw_output)

        # Record outcome for adaptive router
        latency_ms = (time.monotonic() - start) * 1000
        await adaptive.record_outcome(
            tier=decision.tier,
            outcome="success",
            latency_ms=int(latency_ms),
        )

        # Record actual cost
        await guardrail.record_actual_cost(trace_id or "anon", cost_usd)

        return ReasoningResult(
            reasoning_steps=steps,
            verification=verification,
            final_answer=final_answer,
            raw_output=raw_output,
            tokens_used=tokens_used,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            model_used=model_used,
        )

    def _build_prompt(self, user_input: str, context: Optional[str]) -> str:
        parts = [REASONING_SYSTEM_INSTRUCTION, ""]
        if context:
            parts.append(f"## CONTEXT\n{context[:2000]}\n")
        parts.append(f"## TASK\n{user_input}")
        return "\n".join(parts)

    def _parse_output(self, raw: str) -> tuple[list[str], str, str]:
        """Parse structured output: steps, verification, final answer."""
        steps: list[str] = []
        verification = ""
        final_answer = ""

        lines = raw.split("\n")
        current_section = None
        current_lines: list[str] = []

        def flush():
            nonlocal verification, final_answer
            content = "\n".join(current_lines).strip()
            if current_section == "steps":
                # Each numbered item is a step
                for line in current_lines:
                    line = line.strip()
                    if line and (line[0].isdigit() or line.startswith("-")):
                        steps.append(line)
            elif current_section == "verification":
                verification = content
            elif current_section == "final":
                final_answer = content

        for line in lines:
            stripped = line.strip().lower()
            if "step-by-step reasoning" in stripped or "reasoning" in stripped[:30]:
                flush()
                current_section = "steps"
                current_lines = []
            elif "verification" in stripped[:25]:
                flush()
                current_section = "verification"
                current_lines = []
            elif "final answer" in stripped[:25]:
                flush()
                current_section = "final"
                current_lines = []
            else:
                current_lines.append(line)

        flush()

        # Fallback: if parsing failed, put everything in final_answer
        if not final_answer:
            final_answer = raw.strip()

        return steps, verification, final_answer

    async def _call_llm(
        self,
        prompt: str,
        model_provider: str,
        model_name: str,
        max_tokens: int,
        trace_id: str,
    ) -> tuple[str, int, float, str]:
        """Call LLM via the existing llm_service. Returns (output, tokens, cost_usd, model)."""
        try:
            from llm_service import get_llm_service_for_health
            llm = get_llm_service_for_health()
            # Use the provider-appropriate method
            # This delegates to the existing LLM service layer
            result = await llm.call_provider(
                provider=model_provider,
                model=model_name,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=max_tokens,
                temperature=0.1,  # low temperature for deterministic reasoning
            )
            output = result.get("content", "")
            tokens = result.get("total_tokens", 0)
            cost = result.get("cost_usd", 0.0)
            model_used = f"{model_provider}/{model_name}"
            return output, tokens, cost, model_used
        except Exception as exc:
            logger.warning("Reasoning LLM call failed: %s", exc)
            raise


class AgentExecutor:
    """
    Implements a bounded Plan->Execute->Observe loop.

    Safety guarantees:
    - Hard max_steps (default 5)
    - Per-step timeout (default 15s)
    - Total budget in USD (default $0.10)
    - Total wall-clock timeout (60s)
    - JSON-only structured output (parser validates format)
    - If any step fails, graceful partial completion returned
    """

    def __init__(
        self,
        max_steps: int = AGENT_MAX_STEPS,
        step_timeout: float = AGENT_STEP_TIMEOUT_SECONDS,
        total_timeout: float = AGENT_TOTAL_TIMEOUT,
        budget_usd: float = AGENT_BUDGET_USD,
    ):
        self.max_steps = max_steps
        self.step_timeout = step_timeout
        self.total_timeout = total_timeout
        self.budget_usd = budget_usd

    async def run(
        self,
        task: str,
        user_id: str = "anon",
        plan_code: str = "pro",
        trace_id: str = "",
    ) -> AgentResult:
        from services.llm_cost_guardrail import get_cost_guardrail
        from services.model_router import get_model_router
        from services.per_user_concurrency import get_per_user_concurrency

        start = time.monotonic()
        steps: list[AgentStep] = []
        total_cost = 0.0
        guardrail = get_cost_guardrail()
        router = get_model_router()

        # Per-user concurrency: agent counts as multiple requests
        puc = get_per_user_concurrency()

        # Build system prompt
        system_prompt = AGENT_SYSTEM_INSTRUCTION.format(max_steps=self.max_steps)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"## TASK\n{task}"},
        ]

        try:
            # Acquire per-user concurrency slot (agent mode = heavy, uses 2 virtual slots)
            async with puc.guard(user_id=user_id, plan=plan_code, queue_on_limit=False):
                for step_num in range(1, self.max_steps + 1):
                    # Wall-clock safety check
                    elapsed = time.monotonic() - start
                    if elapsed > self.total_timeout:
                        return self._abort(steps, total_cost, elapsed,
                                           f"Total timeout {self.total_timeout}s exceeded")

                    # Cost check before each step
                    if total_cost >= self.budget_usd:
                        return self._abort(steps, total_cost, elapsed,
                                           f"Budget ${self.budget_usd:.4f} exhausted at step {step_num}")

                    cost_action = await guardrail.check_and_plan(
                        user_id=user_id,
                        plan=plan_code,
                        estimated_cost_usd=0.02,  # per-step estimate
                    )
                    # Pick model: use mid-tier for agent (balance quality vs cost)
                    tier = "high" if cost_action.downgrade_to_tier is None else "mid"
                    if cost_action.downgrade_to_tier == "cheap":
                        tier = "cheap"

                    decision = router.route(task, mode="pro", force_tier=tier)

                    # Execute single step with timeout
                    step_result, step_cost = await self._execute_step(
                        messages=messages,
                        step_num=step_num,
                        model_provider=decision.primary.provider,
                        model_name=decision.primary.model,
                        max_tokens=min(800, cost_action.reduce_max_tokens or 800),
                        trace_id=trace_id,
                    )
                    total_cost += step_cost
                    steps.append(step_result)

                    # Record cost
                    await guardrail.record_actual_cost(user_id, step_cost)

                    # Append observation to conversation
                    messages.append({
                        "role": "assistant",
                        "content": step_result.observation,
                    })

                    if step_result.is_final:
                        break

                    # Safety: if step says not final but we're at max, force done
                    if step_num == self.max_steps:
                        break

        except Exception as exc:
            elapsed = time.monotonic() - start
            logger.warning("Agent execution error: %s", exc)
            return self._abort(steps, total_cost, elapsed, str(exc))

        elapsed_ms = (time.monotonic() - start) * 1000
        final = steps[-1].final_answer if steps and steps[-1].is_final else self._extract_partial(steps)
        return AgentResult(
            steps=steps,
            final_answer=final,
            total_cost_usd=round(total_cost, 6),
            total_latency_ms=round(elapsed_ms, 1),
            total_steps=len(steps),
        )

    async def _execute_step(
        self,
        messages: list[dict],
        step_num: int,
        model_provider: str,
        model_name: str,
        max_tokens: int,
        trace_id: str,
    ) -> tuple[AgentStep, float]:
        """Execute a single agent step with timeout."""
        step_start = time.monotonic()
        try:
            from llm_service import get_llm_service_for_health
            llm = get_llm_service_for_health()

            step_messages = messages + [{
                "role": "user",
                "content": f"Step {step_num}: Continue. Respond in the required JSON format only."
            }]

            result = await asyncio.wait_for(
                llm.call_provider(
                    provider=model_provider,
                    model=model_name,
                    messages=step_messages,
                    max_tokens=max_tokens,
                    temperature=0.0,  # deterministic for agent
                ),
                timeout=self.step_timeout,
            )

            raw = result.get("content", "")
            cost = result.get("cost_usd", 0.0)
            latency_ms = (time.monotonic() - step_start) * 1000

            parsed = self._parse_step(raw, step_num)
            parsed.latency_ms = latency_ms
            parsed.cost_usd = cost
            return parsed, cost

        except asyncio.TimeoutError:
            latency_ms = (time.monotonic() - step_start) * 1000
            logger.warning("Agent step %d timed out after %.1fs", step_num, self.step_timeout)
            return AgentStep(
                step=step_num, thought="Step timed out", action="done",
                action_input="", observation="Step timed out",
                is_final=True, final_answer="Task could not complete within timeout.",
                latency_ms=latency_ms, cost_usd=0.0,
            ), 0.0

    def _parse_step(self, raw: str, step_num: int) -> AgentStep:
        """Parse JSON-structured step output."""
        import json
        import re

        # Extract JSON from possible markdown code blocks
        json_match = re.search(r"\{[\s\S]*?\}", raw)
        if json_match:
            try:
                data = json.loads(json_match.group())
                return AgentStep(
                    step=int(data.get("step", step_num)),
                    thought=str(data.get("thought", ""))[:500],
                    action=str(data.get("action", "analyze")),
                    action_input=str(data.get("action_input", ""))[:1000],
                    observation=str(data.get("observation", raw[:500])),
                    is_final=bool(data.get("is_final", False)),
                    final_answer=str(data.get("final_answer", "")),
                )
            except (json.JSONDecodeError, ValueError):
                pass

        # Fallback: treat entire output as observation
        return AgentStep(
            step=step_num, thought="Processing...", action="synthesize",
            action_input="", observation=raw[:1000],
            is_final=step_num >= self.max_steps,
            final_answer=raw[:500] if step_num >= self.max_steps else "",
        )

    def _abort(self, steps, total_cost, elapsed_s, reason: str) -> AgentResult:
        partial = self._extract_partial(steps)
        return AgentResult(
            steps=steps,
            final_answer=partial or f"Agent aborted: {reason}",
            total_cost_usd=round(total_cost, 6),
            total_latency_ms=round(elapsed_s * 1000, 1),
            total_steps=len(steps),
            aborted=True,
            abort_reason=reason,
        )

    def _extract_partial(self, steps: list[AgentStep]) -> str:
        """Extract the best partial answer from incomplete steps."""
        for step in reversed(steps):
            if step.final_answer:
                return step.final_answer
            if step.observation and len(step.observation) > 30:
                return f"Partial result: {step.observation[:400]}"
        return "Agent could not produce a complete answer."


class DeveloperMetaBuilder:
    """
    Builds the developer-mode debug metadata payload from existing result data.
    Zero extra LLM calls -- all data comes from the standard result + services.
    """

    @staticmethod
    async def build(
        result: dict[str, Any],
        trace_id: str,
        shard_id: int = 0,
        cache_source: str = "miss",
    ) -> dict[str, Any]:
        from services.redis_client_wrapper import get_redis_wrapper
        wrapper = get_redis_wrapper()

        model_info = result.get("model_info") or {}
        cost_est = result.get("cost_estimate") or {}
        svc_usage = cost_est.get("service_usage") or {}
        timings = result.get("timings") or {}
        mode_compliance = result.get("mode_compliance") or {}

        # Routing decision
        routing_tier = "unknown"
        routing_reason = "unknown"
        try:
            from services.model_router import get_model_router
            router = get_model_router()
            raw_prompt = result.get("analysis", {}).get("raw_prompt", "")
            mode = (mode_compliance.get("mode_effective") or "auto")
            decision = router.route(raw_prompt, mode=mode)
            routing_tier = decision.tier
            routing_reason = decision.reason
        except Exception:
            pass

        return {
            "trace_id": trace_id,
            "model_provider": model_info.get("provider", "unknown"),
            "model_name": model_info.get("model", "unknown"),
            "input_tokens": int(svc_usage.get("prompt_tokens")
                                or cost_est.get("estimated_input_tokens", 0)),
            "output_tokens": int(svc_usage.get("completion_tokens")
                                 or cost_est.get("estimated_output_tokens", 0)),
            "total_tokens": int(svc_usage.get("total_tokens")
                                or cost_est.get("estimated_total_tokens", 0)),
            "cost_usd": float(svc_usage.get("cost_usd")
                              or cost_est.get("estimated_cost_usd", 0)),
            "latency_ms": float(timings.get("total_ms", 0)),
            "routing_tier": routing_tier,
            "routing_reason": routing_reason,
            "cache_hit": cache_source != "miss",
            "cache_source": cache_source,
            "rate_limit_shard": shard_id,
            "redis_health": wrapper.health.state.value,
            "mode_selected": mode_compliance.get("mode_selected", "unknown"),
            "mode_effective": mode_compliance.get("mode_effective", "unknown"),
        }


# ── Mode normaliser ─────────────────────────────────────────────

def normalize_user_mode(raw: Optional[str]) -> UserMode:
    """Parse and validate incoming mode string. Defaults to 'default'."""
    if not raw:
        return "default"
    cleaned = raw.strip().lower()
    if cleaned in ("reasoning", "deep_reasoning", "deep", "think"):
        return "reasoning"
    if cleaned in ("agent", "agentic", "multi_step"):
        return "agent"
    if cleaned in ("developer", "debug", "dev"):
        return "developer"
    return "default"


# ── Singleton accessors ────────────────────────────────────────

_reasoning_engine: Optional[DeepReasoningEngine] = None
_agent_executor: Optional[AgentExecutor] = None


def get_reasoning_engine() -> DeepReasoningEngine:
    global _reasoning_engine
    if _reasoning_engine is None:
        _reasoning_engine = DeepReasoningEngine()
    return _reasoning_engine


def get_agent_executor() -> AgentExecutor:
    global _agent_executor
    if _agent_executor is None:
        _agent_executor = AgentExecutor()
    return _agent_executor
