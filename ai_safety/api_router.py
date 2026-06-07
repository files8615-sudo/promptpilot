"""
ai_safety.api_router
======================
FastAPI router for AI Safety Engine endpoints.
Exposes safety checking as a service to the rest of the Prompt Engine.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional
from pydantic import BaseModel

try:
    from fastapi import APIRouter, HTTPException, Depends
    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False
    # Mock APIRouter if FastAPI is not installed, so the module still imports
    class APIRouter:
        def get(self, *args, **kwargs): return lambda f: f
        def post(self, *args, **kwargs): return lambda f: f
    def HTTPException(*args, **kwargs): return Exception(*args)

from .threat_models import ToolAccessRequest
from .validation_pipeline import safety_pipeline
from .telemetry import safety_telemetry
from .anomaly_detector import anomaly_detector

try:
    from dependencies import get_current_user_payload
    from services.auth_service import _extract_role_from_payload
    HAS_AUTH_DEPS = True
except ImportError:
    HAS_AUTH_DEPS = False
    def get_current_user_payload(*args, **kwargs): return {}
    def _extract_role_from_payload(payload): return "user"

router = APIRouter(prefix="/safety", tags=["AI Safety"])
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
# Pydantic Models
# ─────────────────────────────────────────────

class MessageModel(BaseModel):
    role: str
    content: str


class ToolReqModel(BaseModel):
    tool_name: str
    arguments: Dict[str, Any] = {}


class PreFlightRequest(BaseModel):
    prompt: str
    messages: List[MessageModel] = []
    session_id: str = "default_session"
    user_id: str = "anonymous"
    user_role: str = "user"
    requested_tools: List[ToolReqModel] = []
    requested_actions: List[str] = []
    provider_id: str = "unknown"
    request_id: Optional[str] = None


class PostFlightRequest(BaseModel):
    request_id: str
    session_id: str
    user_id: str
    provider_response: str
    token_count: int = 0
    cost_usd: float = 0.0


class ToolOutputRequest(BaseModel):
    tool_name: str
    output: str


# ─────────────────────────────────────────────
# Endpoints
# ─────────────────────────────────────────────

@router.post("/pre-flight")
async def check_pre_flight(req: PreFlightRequest, token_payload: Dict[str, Any] = Depends(get_current_user_payload)):
    """
    Validate an AI request before sending it to a provider.
    Runs injection detection, sanitization, risk classification, and tool guard.
    """
    if not HAS_FASTAPI:
        raise Exception("FastAPI not installed")

    # Convert Pydantic models to domain models
    messages_dict = [{"role": m.role, "content": m.content} for m in req.messages]
    tools = [
        ToolAccessRequest(tool_name=t.tool_name, arguments=t.arguments,
                          user_id=req.user_id, session_id=req.session_id)
        for t in req.requested_tools
    ]

    user_id = token_payload.get("sub", req.user_id) if HAS_AUTH_DEPS else req.user_id
    user_role = _extract_role_from_payload(token_payload) if HAS_AUTH_DEPS else req.user_role

    ctx, is_blocked = safety_pipeline.pre_flight(
        prompt=req.prompt,
        messages=messages_dict,
        session_id=req.session_id,
        user_id=user_id,
        user_role=user_role,
        requested_tools=tools,
        requested_actions=req.requested_actions,
        provider_id=req.provider_id,
        request_id=req.request_id,
    )

    return {
        "verdict": ctx.verdict.value,
        "blocked": is_blocked,
        "blocked_reason": ctx.blocked_reason,
        "sanitized_prompt": ctx.sanitized_prompt,
        "pii_masked": ctx.pii_masked,
        "threat_count": len(ctx.threats),
        "risk_score": ctx.risk_profile.overall_score if ctx.risk_profile else 0,
        "request_id": ctx.request_id,
        "threats": [
            {
                "type": t.threat_type.value,
                "severity": t.severity.value,
                "rule_id": t.rule_id
            } for t in ctx.threats
        ]
    }


@router.post("/post-flight")
async def check_post_flight(req: PostFlightRequest):
    """
    Validate a provider's response before sending it to the user.
    Checks for system prompt leaks, toxicity, and action embedding.
    """
    if not HAS_FASTAPI:
        raise Exception("FastAPI not installed")

    # Reconstruct a dummy PreFlightContext to pass to post_flight
    # In a real system, you'd fetch this from a cache using request_id
    from .validation_pipeline import PreFlightContext
    from .threat_models import SafetyVerdict
    
    dummy_ctx = PreFlightContext(
        request_id=req.request_id, session_id=req.session_id,
        user_id=req.user_id, user_role="user",
        original_prompt="", sanitized_prompt="", messages=[], threats=[],
        pii_masked=False, verdict=SafetyVerdict.PASS
    )

    post_ctx, is_blocked = safety_pipeline.post_flight(
        provider_response=req.provider_response,
        pre_flight_ctx=dummy_ctx,
        token_count=req.token_count,
        cost_usd=req.cost_usd,
    )

    return {
        "verdict": post_ctx.verdict.value,
        "blocked": is_blocked,
        "validated_response": post_ctx.validated_response,
        "risk_score": post_ctx.validation_result.risk_score if post_ctx.validation_result else 0,
        "threat_count": len(post_ctx.validation_result.threats) if post_ctx.validation_result else 0,
    }


@router.post("/tool-output")
async def scan_tool_output(req: ToolOutputRequest):
    """
    Scan tool output for indirect prompt injections before feeding it back to the LLM.
    """
    if not HAS_FASTAPI:
        raise Exception("FastAPI not installed")

    sanitized = await safety_pipeline._scan_tool_output(req.tool_name, req.output)
    return {
        "sanitized_output": sanitized
    }


@router.get("/metrics")
async def get_metrics():
    """Retrieve safety telemetry and anomaly detection metrics."""
    return {
        "telemetry": safety_telemetry.global_stats(),
        "anomaly_detector": anomaly_detector.global_stats(),
    }
