"""Input validation, sanitization, and request building utilities for the prompts router."""
from __future__ import annotations

import html
import os
from dataclasses import asdict
from typing import Any, Optional

from main import PromptRequest
from services.analyzer import HeuristicPromptAnalyzer
from shared_state import PromptAnalysisRequest, SuggestPromptsRequest


MAX_OUTPUT_LENGTH = int(os.getenv("MAX_OUTPUT_LENGTH", "40000"))

FAST_MODE_ALLOWED_MODELS = {
    "llama-3.1-8b-instant",
    "llama3.1",
    "gemini-1.5-flash",
}


def _normalize_target_mode(mode: str | None) -> str:
    candidate = (mode or "auto").strip().lower()
    if candidate == "smart":
        return "pro"
    if candidate in {"auto", "fast", "pro", "architect"}:
        return candidate
    return "auto"


def _allow_openai_enhancer() -> bool:
    return os.getenv("ENABLE_OPENAI_ENHANCER", "false").strip().lower() in {"1", "true", "yes", "on"}


def _allow_loadtest_bypass(request) -> bool:
    from fastapi import Request
    enabled = os.getenv("ENABLE_LOADTEST_BYPASS", "false").strip().lower() in {"1", "true", "yes", "on"}
    client_host = request.client.host if request.client else ""
    is_loopback = client_host in {"127.0.0.1", "::1", "localhost"}
    return enabled and is_loopback and request.headers.get("X-Loadtest-Bypass", "").strip() == "1"


def _allow_loadtest_ws_bypass(websocket, payload: dict[str, Any]) -> bool:
    """
    Returns True only when ALL three conditions are met:
      1. ENABLE_LOADTEST_BYPASS env var is explicitly set (only allowed in
         dev/local/test environments — enforced by the fail-safe in api.py).
      2. The connection originates from a loopback address (127.0.0.1 / ::1).
      3. The *connection-time* header X-Loadtest-Bypass: 1 is present.

    SECURITY FIX: payload_flag (bool(payload.get("loadtest_bypass"))) has been
    removed. A client-controlled JSON field in a WS message body MUST NOT serve
    as an authentication bypass signal — any connected client could send it.
    Only connection-time headers set before the WebSocket handshake are acceptable.
    """
    enabled = os.getenv("ENABLE_LOADTEST_BYPASS", "false").strip().lower() in {"1", "true", "yes", "on"}
    client_host = websocket.client.host if websocket.client else ""
    is_loopback = client_host in {"127.0.0.1", "::1", "localhost"}
    header_flag = websocket.headers.get("X-Loadtest-Bypass", "").strip() == "1"
    return enabled and is_loopback and header_flag



def _estimate_tokens(text: str) -> int:
    return max(1, int(len((text or "").strip()) / 4))


def _sanitize_text(value: str | None, limit: int = 5000) -> str:
    return html.escape((value or "").strip())[:limit]


def _sanitize_list(values: Optional[list[str]], item_limit: int = 500, max_items: int = 16) -> list[str]:
    cleaned: list[str] = []
    for value in values or []:
        sanitized = _sanitize_text(value, item_limit)
        if sanitized:
            cleaned.append(sanitized)
        if len(cleaned) >= max_items:
            break
    return cleaned


def _coerce_model_for_mode(prompt_request: PromptRequest) -> None:
    if _normalize_target_mode(prompt_request.target_mode) == "fast":
        prompt_request.model_provider = "groq"
        if prompt_request.model_name not in FAST_MODE_ALLOWED_MODELS:
            prompt_request.model_name = "llama-3.1-8b-instant"


def _prompt_request_cache_payload(prompt_request: PromptRequest) -> dict[str, Any]:
    payload = asdict(prompt_request)
    payload["target_mode"] = _normalize_target_mode(prompt_request.target_mode)
    payload["prompt"] = payload.get("raw_prompt", "")
    return payload


def _build_prompt_request_from_analysis_request(request: PromptAnalysisRequest) -> PromptRequest:
    prompt_request = PromptRequest(
        raw_prompt=_sanitize_text(request.raw_prompt, 10000),
        request_id=_sanitize_text(request.request_id, 120),
        audience=_sanitize_text(request.audience, 200),
        output_format=_sanitize_text(request.output_format, 200),
        tone=_sanitize_text(request.tone, 100),
        domain=_sanitize_text(request.domain, 100),
        chatbot_name=_sanitize_text(request.chatbot_name or "AI chatbot", 80) or "AI chatbot",
        constraints=_sanitize_list(request.constraints, item_limit=400, max_items=20),
        context_notes=_sanitize_list(request.context_notes, item_limit=800, max_items=20),
        model_provider=_sanitize_text(request.model_provider or "groq", 50) or "groq",
        model_name=_sanitize_text(request.model_name or "llama-3.1-8b-instant", 80) or "llama-3.1-8b-instant",
        ab_test_enabled=bool(request.ab_test_enabled),
        compare_models=_sanitize_list(request.compare_models, item_limit=80, max_items=8),
        competitive_context=_sanitize_text(request.competitive_context, 500),
        channel_focus=_sanitize_text(request.channel_focus, 300),
        budget_resources=_sanitize_text(request.budget_resources, 300),
        differentiation=_sanitize_text(request.differentiation, 200),
        force_ui_requirements=bool(request.force_ui_requirements),
        target_mode=_normalize_target_mode(request.target_mode),
        bypass_cache=bool(request.bypass_cache),
        compression_enabled=bool(request.compression_enabled),
        target_reduction_pct=float(request.target_reduction_pct or 35.0),
        token_cap=request.token_cap,
        workflow_profile=_sanitize_text(request.workflow_profile or "general", 64) or "general",
        deployment_mode=_sanitize_text(request.deployment_mode or "optimized", 32) or "optimized",
        traffic_type=_sanitize_text(request.traffic_type or "real", 16) or "real",
        baseline_provider=_sanitize_text(request.baseline_provider, 50),
        baseline_model_name=_sanitize_text(request.baseline_model_name, 100),
        auto_fix_mode=bool(request.auto_fix_mode),
        debug_mode=bool(request.debug_mode),
        enable_optimization=bool(request.enable_optimization),
    )
    _coerce_model_for_mode(prompt_request)
    return prompt_request


def _build_prompt_request_from_suggest_request(request: SuggestPromptsRequest) -> PromptRequest:
    prompt_request = PromptRequest(
        raw_prompt=_sanitize_text(request.text, 10000),
        audience=_sanitize_text(request.audience, 200),
        output_format=_sanitize_text(request.output_format, 200),
        tone=_sanitize_text(request.tone, 100),
        model_provider=_sanitize_text(request.model_provider or "groq", 50) or "groq",
        model_name=_sanitize_text(request.model_name or "llama-3.1-8b-instant", 80) or "llama-3.1-8b-instant",
        force_ui_requirements=bool(request.force_ui_requirements),
        target_mode=_normalize_target_mode(request.target_mode),
        bypass_cache=bool(request.bypass_cache),
        compression_enabled=bool(request.compression_enabled),
        target_reduction_pct=float(request.target_reduction_pct or 35.0),
        token_cap=request.token_cap,
        auto_fix_mode=bool(request.auto_fix_mode),
        debug_mode=bool(request.debug_mode),
        enable_optimization=False,
    )
    _coerce_model_for_mode(prompt_request)
    return prompt_request
