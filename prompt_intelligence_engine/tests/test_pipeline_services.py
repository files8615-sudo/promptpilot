from __future__ import annotations

import pytest

from prompt_intelligence_engine.app.domain.models import (
    ContextItem,
    ContextScope,
    PipelineMode,
    PromptRequest,
    ProviderName,
    ResolvedContext,
)
from prompt_intelligence_engine.app.services.intent_service import IntentService
from prompt_intelligence_engine.app.services.prompt_builder_service import PromptBuilderService
from prompt_intelligence_engine.app.services.task_graph_service import TaskGraphService


@pytest.mark.asyncio
async def test_intent_service_identifies_debug_requests() -> None:
    request = PromptRequest(
        tenant_id="tenant-a",
        user_id="user-a",
        prompt="Debug this traceback and explain the failure.",
        mode=PipelineMode.BALANCED,
    )
    intent = await IntentService().analyze(request)

    assert intent.intent.value == "debug"
    assert intent.confidence >= 0.8
    assert "debug" in intent.tags


@pytest.mark.asyncio
async def test_prompt_builder_embeds_tasks_and_context() -> None:
    request = PromptRequest(
        tenant_id="tenant-a",
        user_id="user-a",
        prompt="Summarize the migration steps.",
        mode=PipelineMode.FAST,
    )
    intent = await IntentService().analyze(request)
    graph = await TaskGraphService().build(intent)
    context = ResolvedContext(
        items=[
            ContextItem(key="memory.recent", value="Use concise bullet points.", scope=ContextScope.MEMORY, score=0.9),
            ContextItem(key="policy", value="Do not invent facts.", scope=ContextScope.SYSTEM, score=1.0),
        ],
        summary="Typed test context",
        cache_hit=False,
    )

    bundle = await PromptBuilderService().build(
        request=request,
        intent=intent,
        task_graph=graph,
        context=context,
        provider=ProviderName.OPENAI,
        model="gpt-4.1-mini",
    )

    assert "Return only JSON" in bundle.system_prompt
    assert "Summarize the migration steps" in bundle.user_prompt
    assert len(bundle.messages) == 2