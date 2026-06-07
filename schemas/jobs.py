from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AnalyzeJobRequest(BaseModel):
    raw_prompt: str = Field(..., min_length=5, max_length=10000)
    request_id: Optional[str] = Field(None, max_length=120)
    audience: Optional[str] = Field("", max_length=100)
    output_format: Optional[str] = Field("", max_length=100)
    tone: Optional[str] = Field("", max_length=50)
    domain: Optional[str] = Field("", max_length=50)
    chatbot_name: Optional[str] = Field("AI chatbot", max_length=50)
    constraints: list[str] = Field(default_factory=list)
    context_notes: list[str] = Field(default_factory=list)
    model_provider: Optional[str] = Field("groq", max_length=50)
    model_name: Optional[str] = Field("llama-3.1-8b-instant", max_length=100)
    force_ui_requirements: bool = False
    target_mode: str = Field("auto", max_length=20)
    enable_optimization: bool = False
    bypass_cache: bool = False
    workflow_profile: Optional[str] = Field("general", max_length=64)
    deployment_mode: Optional[str] = Field("optimized", pattern="^(optimized|shadow)$")
    traffic_type: Optional[str] = Field("real", pattern="^(real|partial|synthetic)$")
    baseline_provider: Optional[str] = Field("", max_length=50)
    baseline_model_name: Optional[str] = Field("", max_length=100)
    priority: Literal["normal", "high"] = "normal"


class AnalyzeJobAccepted(BaseModel):
    job_id: str
    status: Literal["queued"]
    queue: str
    created_at: str


class AnalyzeJobStatus(BaseModel):
    job_id: str
    status: Literal["queued", "running", "completed", "failed", "unknown"]
    queue: Optional[str] = None
    created_at: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    error: Optional[str] = None
    result: Optional[dict[str, Any]] = None
