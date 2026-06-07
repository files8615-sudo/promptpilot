from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from prompt_intelligence_engine.app.domain.models import PipelineResult, PromptRequest


class OptimizePromptRequest(PromptRequest):
    model_config = ConfigDict(extra="forbid")


class OptimizePromptResponse(PipelineResult):
    model_config = ConfigDict(extra="forbid")


class JobSubmissionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str
    status: str = "queued"


class JobStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str
    status: str
    payload: dict = Field(default_factory=dict)
    result: dict | None = None
    error: str | None = None


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: str
    status: str
    database: str
    redis: str