from pydantic import BaseModel
from typing import List, Optional

class PromptAnalysisRequest(BaseModel):
    raw_prompt: str
    audience: Optional[str] = ""
    output_format: Optional[str] = ""
    tone: Optional[str] = ""
    domain: Optional[str] = ""
    chatbot_name: Optional[str] = "AI chatbot"
    constraints: Optional[List[str]] = []
    context_notes: Optional[List[str]] = []
    enable_optimization: Optional[bool] = False
    model_provider: Optional[str] = "openai"
    model_name: Optional[str] = "gpt-5.2"
    ab_test_enabled: Optional[bool] = False
    compare_models: Optional[List[str]] = []
    organization_id: Optional[int] = None
    workspace_id: Optional[int] = None
    competitive_context: Optional[str] = ""
    channel_focus: Optional[str] = ""
    budget_resources: Optional[str] = ""
    differentiation: Optional[str] = ""
    force_ui_requirements: Optional[bool] = False
    workflow_profile: Optional[str] = "general"
    deployment_mode: Optional[str] = "optimized"
    traffic_type: Optional[str] = "real"
    baseline_provider: Optional[str] = ""
    baseline_model_name: Optional[str] = ""

class SuggestPromptsRequest(BaseModel):
    text: str
    audience: Optional[str] = ""
    output_format: Optional[str] = ""
    tone: Optional[str] = ""
    model_provider: Optional[str] = "openai"
    model_name: Optional[str] = "gpt-5.2"
    force_ui_requirements: Optional[bool] = False
