from __future__ import annotations

from prompt_intelligence_engine.app.domain.models import IntentResult, TaskGraph, TaskNode, TaskStatus


class TaskGraphService:
    async def build(self, intent: IntentResult) -> TaskGraph:
        nodes = [
            TaskNode(
                id="intent",
                name="Validate Intent",
                description="Confirm the semantic target and any hard constraints.",
                status=TaskStatus.COMPLETED,
            ),
            TaskNode(
                id="context",
                name="Resolve Context",
                description="Collect request, memory, and policy context.",
                dependencies=["intent"],
            ),
            TaskNode(
                id="prompt",
                name="Build Prompt",
                description="Compose the instruction envelope and response schema.",
                dependencies=["context"],
            ),
            TaskNode(
                id="execution",
                name="Execute LLM Call",
                description="Generate the optimized output with the selected provider.",
                dependencies=["prompt"],
            ),
            TaskNode(
                id="evaluation",
                name="Evaluate Output",
                description="Score quality, safety, and usefulness.",
                dependencies=["execution"],
            ),
            TaskNode(
                id="optimizer",
                name="Optimize and Persist",
                description="Revise if needed and store memory artifacts.",
                dependencies=["evaluation"],
            ),
        ]

        if intent.risk_level == "high":
            nodes.insert(
                2,
                TaskNode(
                    id="policy",
                    name="Apply Policy Gates",
                    description="Block unsafe transformations before execution.",
                    dependencies=["context"],
                ),
            )
            nodes[-1].dependencies = ["evaluation", "policy"]

        return TaskGraph(nodes=nodes, entrypoint="intent")