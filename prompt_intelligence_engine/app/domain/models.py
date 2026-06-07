from __future__ import annotations

from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class PipelineMode(str, Enum):
    FAST = "fast"
    BALANCED = "balanced"
    DEEP = "deep"


class ProviderName(str, Enum):
    OPENAI = "openai"
    ANTHROPIC = "anthropic"


class IntentType(str, Enum):
    ANALYZE = "analyze"
    GENERATE = "generate"
    REFACTOR = "refactor"
    DEBUG = "debug"
    SUMMARIZE = "summarize"
    PLAN = "plan"
    COMPARE = "compare"
    UNKNOWN = "unknown"


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ContextScope(str, Enum):
    REQUEST = "request"
    MEMORY = "memory"
    SYSTEM = "system"
    EXTERNAL = "external"


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str
    content: str


class PromptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(default_factory=lambda: uuid4().hex)
    tenant_id: str
    user_id: str
    prompt: str
    mode: PipelineMode = PipelineMode.BALANCED
    provider_preference: ProviderName | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    memory_keys: list[str] = Field(default_factory=list)
    defer_execution: bool = False


class IntentResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: IntentType
    confidence: float = Field(ge=0.0, le=1.0)
    summary: str
    risk_level: str
    constraints: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class TaskNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    description: str
    dependencies: list[str] = Field(default_factory=list)
    status: TaskStatus = TaskStatus.PENDING


class TaskGraph(BaseModel):
    model_config = ConfigDict(extra="forbid")

    graph_id: str = Field(default_factory=lambda: uuid4().hex)
    nodes: list[TaskNode]
    entrypoint: str


class ContextItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    value: str
    scope: ContextScope
    score: float = Field(ge=0.0, le=1.0)


class ResolvedContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ContextItem] = Field(default_factory=list)
    summary: str
    cache_hit: bool = False


class PromptBundle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    system_prompt: str
    user_prompt: str
    messages: list[ChatMessage]
    provider: ProviderName
    model: str


class ExecutionArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: ProviderName
    model: str
    raw_output: str
    latency_ms: int
    token_usage: dict[str, int] = Field(default_factory=dict)
    finish_reason: str | None = None


class EvaluationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: float = Field(ge=0.0, le=1.0)
    rubric: dict[str, float] = Field(default_factory=dict)
    reasons: list[str] = Field(default_factory=list)
    passed: bool = False


class OptimizationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    optimized_prompt: str
    revision_notes: list[str] = Field(default_factory=list)
    final_score: float = Field(ge=0.0, le=1.0)


class MemoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    value: dict[str, Any]
    tags: list[str] = Field(default_factory=list)
    scope: ContextScope = ContextScope.MEMORY


class PipelineResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str
    intent: IntentResult
    task_graph: TaskGraph
    context: ResolvedContext
    prompt_bundle: PromptBundle
    execution: ExecutionArtifact
    evaluation: EvaluationResult
    optimization: OptimizationResult
    memory_written: bool
    timestamp: str