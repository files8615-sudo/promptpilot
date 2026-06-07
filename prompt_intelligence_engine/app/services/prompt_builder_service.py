from __future__ import annotations

import textwrap

from prompt_intelligence_engine.app.domain.models import ChatMessage, ContextItem, IntentResult, PipelineMode, PromptBundle, PromptRequest, ResolvedContext, TaskGraph
from prompt_intelligence_engine.app.domain.models import ProviderName


class PromptBuilderService:
    async def build(
        self,
        request: PromptRequest,
        intent: IntentResult,
        task_graph: TaskGraph,
        context: ResolvedContext,
        provider: ProviderName,
        model: str,
    ) -> PromptBundle:
        system_prompt = self._build_system_prompt(request.mode, intent, task_graph, context)
        user_prompt = self._build_user_prompt(request.prompt, context.items)
        messages = [
            ChatMessage(role="system", content=system_prompt),
            ChatMessage(role="user", content=user_prompt),
        ]
        return PromptBundle(system_prompt=system_prompt, user_prompt=user_prompt, messages=messages, provider=provider, model=model)

    def revise(self, bundle: PromptBundle, feedback: str) -> PromptBundle:
        revised_user = textwrap.dedent(
            f"""
            {bundle.user_prompt}

            ---
            Evaluation feedback:
            {feedback}

            Revise the response to address every issue and keep the JSON response schema unchanged.
            """
        ).strip()
        return PromptBundle(
            system_prompt=bundle.system_prompt,
            user_prompt=revised_user,
            messages=[ChatMessage(role="system", content=bundle.system_prompt), ChatMessage(role="user", content=revised_user)],
            provider=bundle.provider,
            model=bundle.model,
        )

    def _build_system_prompt(self, mode: PipelineMode, intent: IntentResult, task_graph: TaskGraph, context: ResolvedContext) -> str:
        task_lines = "\n".join(f"- {node.name}: {node.description}" for node in task_graph.nodes)
        context_lines = "\n".join(f"- [{item.scope.value}] {item.key}: {item.value}" for item in context.items)
        return textwrap.dedent(
            f"""
            You are the Prompt Intelligence Engine.
            Your job is to turn the user request into a production-quality prompt artifact.

            Operating mode: {mode.value}
            Intent: {intent.intent.value} | Risk: {intent.risk_level} | Confidence: {intent.confidence:.2f}

            The response must be valid JSON with these keys:
            - optimized_prompt: string
            - rationale: string
            - memory_candidates: array of objects with key, value, tags
            - safety_notes: array of strings
            - task_alignment: array of strings

            Why this is strict: downstream systems need a stable contract to score, cache, and persist results.

            Tasks:
            {task_lines}

            Context:
            {context_lines}

            Rules:
            - Preserve the user's intent.
            - Do not invent unavailable facts.
            - Return only JSON, no markdown fences.
            - Prefer concise, actionable prompt language.
            - If risk is high, include explicit safeguards.
            """
        ).strip()

    def _build_user_prompt(self, prompt: str, context_items: list[ContextItem]) -> str:
        context_section = "\n".join(f"- {item.key}: {item.value}" for item in context_items)
        return textwrap.dedent(
            f"""
            User request:
            {prompt}

            Supporting context:
            {context_section}

            Output schema reminder:
            {{"optimized_prompt": "...", "rationale": "...", "memory_candidates": [], "safety_notes": [], "task_alignment": []}}
            """
        ).strip()