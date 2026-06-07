from __future__ import annotations

from collections import defaultdict, deque
from typing import Optional

from prompt_intelligence_engine.app.core.config import AppConfig
from prompt_intelligence_engine.app.core.logging import get_logger
from prompt_intelligence_engine.app.domain.models import IntentResult, TaskGraph, TaskNode, TaskStatus
from prompt_intelligence_engine.app.infrastructure.llm.factory import ProviderFactory


logger = get_logger("task_graph_builder")


class TaskGraphBuilder:
    """Build task graph (DAG) from intent with LLM-driven decomposition + validation."""

    def __init__(self, config: AppConfig, provider_factory: ProviderFactory) -> None:
        self._config = config
        self._provider_factory = provider_factory

    async def build(self, intent: IntentResult, prompt: Optional[str] = None) -> TaskGraph:
        """Build task graph using LLM decomposition; fall back to heuristic on failure."""
        try:
            return await self._build_llm(intent, prompt)
        except Exception as exc:
            logger.warning("task_graph_builder.llm_failed", error=str(exc))
            return self._build_heuristic(intent)

    async def _build_llm(self, intent: IntentResult, prompt: Optional[str] = None) -> TaskGraph:
        """Use LLM to decompose intent into task steps."""
        provider = self._provider_factory.get_judge_provider()
        model = self._provider_factory.judge_model_name

        from prompt_intelligence_engine.app.domain.models import ChatMessage

        system_prompt = """You are a task decomposer. Given a user intent and optional prompt, break it into subtasks.
Return a JSON array of task objects:
[
  {
    "id": "task_unique_id",
    "name": "task name",
    "description": "what it does",
    "dependencies": ["task_id_1", "task_id_2"] or []
  }
]

Ensure the task graph is acyclic (DAG). Include validation/input, execution, and output steps as needed."""

        user_msg = f"Intent: {intent.summary}\nTask Type: {intent.tags[3] if len(intent.tags) > 3 else 'unknown'}"
        if prompt:
            user_msg += f"\n\nUser Prompt:\n{prompt[:500]}"

        messages = [
            ChatMessage(role="system", content=system_prompt),
            ChatMessage(role="user", content=user_msg),
        ]

        response = await provider.generate(
            messages,
            model=model,
            temperature=0.3,
            timeout_seconds=self._config.llm_timeout_seconds,
        )

        # Extract task array from JSON response
        tasks = self._extract_task_array(response.content)
        if not tasks:
            raise ValueError("Could not extract task array from LLM response")

        # Convert to TaskNode objects and validate DAG
        nodes = []
        task_ids = set()
        for task_def in tasks:
            task_id = task_def.get("id", f"task_{len(nodes)}")
            task_ids.add(task_id)
            node = TaskNode(
                id=task_id,
                name=task_def.get("name", ""),
                description=task_def.get("description", ""),
                dependencies=task_def.get("dependencies", []),
            )
            nodes.append(node)

        # Validate DAG
        self._validate_dag(nodes, task_ids)

        # Determine entrypoint (task with no dependencies)
        entrypoint = next((n.id for n in nodes if not n.dependencies), nodes[0].id if nodes else "root")

        graph = TaskGraph(nodes=nodes, entrypoint=entrypoint)
        return graph

    def _build_heuristic(self, intent: IntentResult) -> TaskGraph:
        """Fallback heuristic task graph."""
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

        # Add policy gates for high-risk intents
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

    def _extract_task_array(self, text: str) -> Optional[list]:
        """Extract task array from LLM JSON response."""
        import json
        import re

        try:
            match = re.search(r"\[.*\]", text, re.DOTALL)
            if match:
                return json.loads(match.group(0))
        except Exception:
            pass
        return None

    def _validate_dag(self, nodes: list[TaskNode], task_ids: set[str]) -> None:
        """Validate that the task graph is a DAG (no cycles)."""
        # Build adjacency list
        graph = defaultdict(list)
        for node in nodes:
            for dep in node.dependencies:
                if dep not in task_ids:
                    raise ValueError(f"Task {node.id} depends on unknown task {dep}")
                graph[dep].append(node.id)

        # DFS to detect cycles
        visited = set()
        rec_stack = set()

        def has_cycle(node_id: str) -> bool:
            visited.add(node_id)
            rec_stack.add(node_id)

            for neighbor in graph[node_id]:
                if neighbor not in visited:
                    if has_cycle(neighbor):
                        return True
                elif neighbor in rec_stack:
                    return True

            rec_stack.remove(node_id)
            return False

        for node_id in task_ids:
            if node_id not in visited:
                if has_cycle(node_id):
                    raise ValueError(f"Cycle detected in task graph starting from {node_id}")

        logger.info("task_graph_builder.dag_valid", task_count=len(nodes))

    def topological_sort(self, graph: TaskGraph) -> list[str]:
        """Return topologically sorted task IDs."""
        node_map = {n.id: n for n in graph.nodes}
        in_degree = defaultdict(int)
        adj_list = defaultdict(list)

        # Build in-degree and adjacency
        for node in graph.nodes:
            if node.id not in in_degree:
                in_degree[node.id] = 0
            for dep in node.dependencies:
                adj_list[dep].append(node.id)
                in_degree[node.id] += 1

        # Kahn's algorithm
        queue = deque([nid for nid in node_map.keys() if in_degree[nid] == 0])
        result = []

        while queue:
            node_id = queue.popleft()
            result.append(node_id)
            for neighbor in adj_list[node_id]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if len(result) != len(graph.nodes):
            raise ValueError("Topological sort failed; cycle detected in graph")

        return result
