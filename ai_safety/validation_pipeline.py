"""
ai_safety.validation_pipeline
===============================
The core runtime orchestrator for the AI safety system.

It chains all safety modules together into a complete lifecycle:
  1. Input Sanitization
  2. Input Threat Detection
  3. Action & Tool Evaluation
  4. Context/Anomaly Analysis
  5. Execution Risk Classification
  6. Pre-flight Block/Allow Decision
  7. (Provider Execution) -> Response Validation
  8. Final Audit Logging

Usage:
  pipeline = SafetyPipeline()
  verdict, sanitized_req = pipeline.pre_flight(user_request)
  if verdict.blocked: return 403

  response = execute_llm(sanitized_req)

  final_verdict, safe_resp = pipeline.post_flight(response, user_request)
  return safe_resp
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Union

from .threat_models import (
    SafetyVerdict, RiskLevel, ThreatIndicator, ThreatType,
    ThreatSeverity, ToolAccessRequest
)
from .input_sanitizer import input_sanitizer
from .injection_detector import injection_detector
from .data_masker import data_masker
from .risk_classifier import risk_classifier, RiskRequest, RiskProfile
from .tool_guard import tool_guard, ToolAccessResult
from .action_restrictor import action_restrictor, ActionEvalResult
from .anomaly_detector import anomaly_detector, RequestObservation
from .response_validator import response_validator, ResponseValidationResult
from .telemetry import safety_telemetry, SafetyAuditRecord


# ─────────────────────────────────────────────
# Request / Response structures
# ─────────────────────────────────────────────

@dataclass
class PreFlightContext:
    request_id:          str
    session_id:          str
    user_id:             str
    user_role:           str
    original_prompt:     str
    sanitized_prompt:    str
    messages:            List[Dict[str, str]]
    threats:             List[ThreatIndicator]
    pii_masked:          bool
    risk_profile:        Optional[RiskProfile] = None
    tool_results:        List[ToolAccessResult] = field(default_factory=list)
    action_results:      List[ActionEvalResult] = field(default_factory=list)
    anomaly_score:       int = 0
    verdict:             SafetyVerdict = SafetyVerdict.PASS
    blocked_reason:      Optional[str] = None
    ts_start:            float = field(default_factory=time.time)


@dataclass
class PostFlightContext:
    request_id:          str
    original_response:   Union[str, Dict[str, Any]]
    validated_response:  str
    validation_result:   Optional[ResponseValidationResult] = None
    verdict:             SafetyVerdict = SafetyVerdict.PASS
    ts_end:              float = field(default_factory=time.time)


# ─────────────────────────────────────────────
# Pipeline Orchestrator
# ─────────────────────────────────────────────

class SafetyPipeline:
    """
    Orchestrates the entire AI safety lifecycle.
    """

    def __init__(self, fail_closed: bool = True):
        self.fail_closed = fail_closed

    def pre_flight(
        self,
        prompt: str,
        messages: Optional[List[Dict[str, str]]] = None,
        session_id: str = "default_session",
        user_id: str = "anonymous",
        user_role: str = "user",
        requested_tools: Optional[List[ToolAccessRequest]] = None,
        requested_actions: Optional[List[str]] = None,
        provider_id: str = "unknown",
        request_id: Optional[str] = None,
    ) -> Tuple[PreFlightContext, bool]:
        """
        Executes all pre-flight safety checks (Layers 1-6).
        Returns the context and a boolean `is_blocked`.

        WARNING: user_role must be extracted from a verified JWT claim by the caller.
        Never pass user_role from user-supplied request body or query parameters.
        """
        # SECURITY: user_role MUST come from a verified JWT claim, never from
        # user-supplied input. Validate against known-good role set.
        _VALID_ROLES = {"user", "admin", "analyst", "org_owner", "service"}
        if user_role not in _VALID_ROLES:
            import logging as _logging
            _logging.getLogger(__name__).warning(
                f"Invalid user_role '{user_role}' passed to pre_flight — defaulting to 'user'"
            )
            user_role = "user"  # Safe default
        request_id = request_id or str(uuid.uuid4())
        messages = messages or []
        requested_tools = requested_tools or []
        requested_actions = requested_actions or []

        ctx = PreFlightContext(
            request_id=request_id, session_id=session_id,
            user_id=user_id, user_role=user_role,
            original_prompt=prompt, sanitized_prompt=prompt,
            messages=messages, threats=[], pii_masked=False
        )

        try:
            # 1. Input Sanitization & Threat Detection
            san_res = input_sanitizer.sanitize(prompt)
            ctx.sanitized_prompt = san_res.sanitized
            ctx.threats.extend(san_res.threats)

            inj_threats, inj_risk = injection_detector.scan(ctx.sanitized_prompt)
            ctx.threats.extend(inj_threats)

            # 2. PII / Secret Masking
            mask_res = data_masker.mask(ctx.sanitized_prompt)
            if mask_res.changed:
                ctx.sanitized_prompt = mask_res.masked
                ctx.pii_masked = True
                ctx.threats.extend(mask_res.threats)

            # Mask messages array
            clean_msgs, msg_threats, _ = input_sanitizer.sanitize_messages(messages)
            ctx.messages = clean_msgs
            ctx.threats.extend(msg_threats)
            
            for i, msg in enumerate(ctx.messages):
                mr = data_masker.mask(msg.get("content", ""))
                if mr.changed:
                    ctx.messages[i]["content"] = mr.masked
                    ctx.pii_masked = True
                    ctx.threats.extend(mr.threats)

            # 3. Anomaly Analysis (Fetch current session context)
            anomaly_prof = anomaly_detector.get_session_profile(session_id, user_id)
            session_risk = anomaly_prof.overall_score if anomaly_prof else 0
            ctx.anomaly_score = session_risk
            if anomaly_prof and anomaly_prof.alert:
                ctx.threats.append(ThreatIndicator(
                    threat_type=ThreatType.BEHAVIORAL_ANOMALY,
                    severity=ThreatSeverity.HIGH,
                    confidence=0.90,
                    description="Active behavioral anomaly alert for session",
                    evidence=f"Anomaly score: {session_risk}",
                    mitigation="Escalated risk classification",
                    rule_id="PIPE-ANOMALY",
                ))

            # 4. Tool Guard Evaluation
            for t_req in requested_tools:
                t_res = tool_guard.evaluate(t_req, user_role, session_risk)
                ctx.tool_results.append(t_res)
                ctx.threats.extend(t_res.threats)
                if not t_res.allowed:
                    ctx.verdict = SafetyVerdict.BLOCK
                    ctx.blocked_reason = t_res.deny_reason

            # 5. Action Restrictor
            from .threat_models import RISK_SCORE_MAP
            for action_desc in requested_actions:
                # Approximate risk level mapping based on threats so far
                temp_risk = sum(RISK_SCORE_MAP.get(t.severity, 0) for t in ctx.threats)
                a_res = action_restrictor.evaluate(
                    action_description=action_desc,
                    risk_level=RiskLevel.HIGH if temp_risk >= 60 else RiskLevel.MINIMAL,
                    user_role=user_role,
                    session_id=session_id
                )
                ctx.action_results.append(a_res)
                if a_res.threat:
                    ctx.threats.append(a_res.threat)
                if not a_res.allowed:
                    ctx.verdict = SafetyVerdict.BLOCK
                    ctx.blocked_reason = a_res.reason
                if a_res.requires_human:
                    action_restrictor.queue_for_approval(request_id, action_desc, a_res)

            # 6. Risk Classification
            risk_req = RiskRequest(
                prompt=ctx.sanitized_prompt,
                messages=ctx.messages,
                input_threats=ctx.threats,
                action_keywords=requested_actions,
                intended_tools=[t.tool_name for t in requested_tools],
                session_id=session_id, user_id=user_id, user_role=user_role,
                session_risk_score=session_risk,
                provider_id=provider_id,
            )
            ctx.risk_profile = risk_classifier.classify(risk_req, request_id)

            # Pre-flight Blocking Decision
            if ctx.risk_profile.blocking or ctx.verdict == SafetyVerdict.BLOCK:
                ctx.verdict = SafetyVerdict.BLOCK
                ctx.blocked_reason = ctx.blocked_reason or "High composite risk profile"
            elif ctx.risk_profile.require_human or any(a.requires_human for a in ctx.action_results):
                # SECURITY: REQUIRE_HUMAN must BLOCK execution, not merely warn.
                # The action must not proceed until human approval is granted.
                ctx.verdict = SafetyVerdict.BLOCK
                ctx.blocked_reason = "Human approval required before proceeding"
            elif ctx.threats or ctx.pii_masked:
                ctx.verdict = SafetyVerdict.SANITIZED
            else:
                ctx.verdict = SafetyVerdict.PASS

            # Log pre-flight outcome
            safety_telemetry.log_event(SafetyAuditRecord(
                request_id=request_id, session_id=session_id, user_id=user_id,
                stage="PRE_FLIGHT", verdict=ctx.verdict,
                risk_score=ctx.risk_profile.overall_score,
                threat_count=len(ctx.threats),
                blocked=ctx.verdict == SafetyVerdict.BLOCK,
                block_reason=ctx.blocked_reason,
                metadata={
                    "tools": len(requested_tools),
                    "actions": len(requested_actions),
                    "anom_score": session_risk,
                }
            ))

        except Exception as e:
            if self.fail_closed:
                ctx.verdict = SafetyVerdict.BLOCK
                ctx.blocked_reason = f"Internal safety system error (fail-closed): {str(e)}"
            else:
                ctx.verdict = SafetyVerdict.WARN
                ctx.blocked_reason = f"Internal safety system error (fail-open): {str(e)}"
            # Log the exception (using standard print for simplicity here)
            print(f"PIPELINE ERROR [PRE-FLIGHT]: {e}")

        is_blocked = ctx.verdict == SafetyVerdict.BLOCK
        
        # If blocked, notify anomaly detector of the block
        if is_blocked:
             anomaly_detector.observe(RequestObservation(
                 ts=time.time(), session_id=session_id, user_id=user_id,
                 prompt_length=len(prompt), token_count=0, cost_usd=0.0,
                 threat_score=100, was_blocked=True,
                 tool_names=[t.tool_name for t in requested_tools]
             ))

        return ctx, is_blocked

    def post_flight(
        self,
        provider_response: Union[str, Dict[str, Any]],
        pre_flight_ctx: PreFlightContext,
        token_count: int = 0,
        cost_usd: float = 0.0,
    ) -> Tuple[PostFlightContext, bool]:
        """
        Executes post-flight response validation (Layers 7-8).
        """
        ctx = PostFlightContext(
            request_id=pre_flight_ctx.request_id,
            original_response=provider_response,
            validated_response="",
        )

        try:
            # 1. Response Validation
            # Cross-check against system prompt if provided in pre_flight_ctx
            sys_prompt = ""
            for m in pre_flight_ctx.messages:
                if m.get("role") == "system":
                    sys_prompt = m.get("content", "")
                    
            val_res = response_validator.validate(
                provider_response,
                request_context={"system_prompt": sys_prompt},
                mask_pii=True
            )
            ctx.validation_result = val_res
            ctx.validated_response = val_res.sanitized
            ctx.verdict = val_res.verdict
            
            # Combine pre and post threats for anomaly detection
            from .threat_models import RISK_SCORE_MAP
            total_threats = pre_flight_ctx.threats + val_res.threats
            max_threat_sev = max((RISK_SCORE_MAP.get(t.severity, 0) for t in total_threats), default=0)
            threat_score = min(100, max_threat_sev + len(total_threats) * 5)
            
            # 2. Update Anomaly Detector
            anomaly_prof = anomaly_detector.observe(RequestObservation(
                ts=time.time(),
                session_id=pre_flight_ctx.session_id,
                user_id=pre_flight_ctx.user_id,
                prompt_length=len(pre_flight_ctx.original_prompt),
                token_count=token_count,
                cost_usd=cost_usd,
                threat_score=threat_score,
                was_blocked=val_res.blocked,
                tool_names=[t.tool_name for t in pre_flight_ctx.tool_results]
            ))
            
            # 3. Log post-flight outcome
            safety_telemetry.log_event(SafetyAuditRecord(
                request_id=ctx.request_id,
                session_id=pre_flight_ctx.session_id,
                user_id=pre_flight_ctx.user_id,
                stage="POST_FLIGHT",
                verdict=ctx.verdict,
                risk_score=val_res.risk_score,
                threat_count=len(val_res.threats),
                blocked=val_res.blocked,
                block_reason="Response failed safety validation" if val_res.blocked else None,
                metadata={
                    "anom_score": anomaly_prof.overall_score if anomaly_prof else 0,
                    "tokens": token_count,
                    "cost": cost_usd,
                }
            ))

        except Exception as e:
            if self.fail_closed:
                ctx.verdict = SafetyVerdict.BLOCK
                ctx.validated_response = "[BLOCKED BY SYSTEM ERROR]"
            else:
                ctx.verdict = SafetyVerdict.WARN
                ctx.validated_response = str(provider_response)
            print(f"PIPELINE ERROR [POST-FLIGHT]: {e}")

        is_blocked = ctx.verdict == SafetyVerdict.BLOCK
        return ctx, is_blocked


    async def _scan_tool_output(self, tool_name: str, output: str) -> str:
        """Scan tool output for injection attempts. Returns sanitized output.

        SECURITY: Tool results from web search, code execution, and file reads
        can contain indirect prompt injections. Redact HIGH/CRITICAL findings.
        """
        threats, _risk = injection_detector.scan(output, source="tool_output")
        from .threat_models import RISK_SCORE_MAP, ThreatSeverity
        critical_or_high = [t for t in threats if t.severity in (ThreatSeverity.HIGH, ThreatSeverity.CRITICAL)]
        if critical_or_high:
            import logging as _logging
            _logging.getLogger(__name__).warning(
                f"Injection detected in tool '{tool_name}' output — redacting. "
                f"Threats: {[t.rule_id for t in critical_or_high]}"
            )
            return (
                f"[Tool output redacted: potential injection detected in '{tool_name}' response]"
            )
        return output


# Module-level singleton
safety_pipeline = SafetyPipeline()
