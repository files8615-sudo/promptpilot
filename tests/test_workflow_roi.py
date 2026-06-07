import json
import time
from collections import deque

from domain.models import PromptRequest
from routers import observability as observability_router
from services.request_executor import ExecutionResult
from services.trace_context import TraceEvent
from services.workflow_roi import build_roi_audit


def _make_execution_result(best_prompt: str) -> ExecutionResult:
    return ExecutionResult(
        trace_id="trace-roi-1",
        request_id="req-roi-1",
        user_id="demo-user",
        complexity_score=0.72,
        tier_selected="mid",
        model_selected="gpt-4o-mini",
        provider_selected="openai",
        routing_reason="quality-preserving route",
        estimated_cost_usd=0.0045,
        guardrail_action_reason="ok",
        tokens_before_compression=320,
        tokens_after_compression=180,
        compression_pct=43.75,
        tokens_in=180,
        tokens_out=220,
        actual_cost_usd=0.00006,
        latency_ms=420,
        roi_score=0.43,
        cost_saved_usd=0.0014,
        best_prompt=best_prompt,
        compliance_report={},
        trace_events=[
            TraceEvent(timestamp=time.time(), phase="classify", decision="support_automation", duration_ms=25, data={}),
            TraceEvent(timestamp=time.time(), phase="route", decision="tier=mid", duration_ms=35, data={}),
            TraceEvent(timestamp=time.time(), phase="guardrail", decision="action=ok", duration_ms=15, data={}),
            TraceEvent(timestamp=time.time(), phase="call_llm", decision="model=gpt-5.2", duration_ms=420, data={}),
            TraceEvent(timestamp=time.time(), phase="record", decision="recorded", duration_ms=20, data={}),
        ],
    )


def test_build_roi_audit_generates_stronger_story_for_structured_prompt():
    request = PromptRequest(
        raw_prompt="Reply to an angry customer asking for a refund.",
        workflow_profile="support_automation",
        deployment_mode="shadow",
        target_mode="pro",
        model_provider="openai",
        model_name="gpt-4o-mini",
        baseline_provider="openai",
        baseline_model_name="gpt-4o",
        audience="support managers",
        output_format="email",
        tone="empathetic",
    )
    best_prompt = """
Primary Objective:
Resolve the refund request while preserving trust.

Constraints:
- Acknowledge frustration.
- Confirm next steps.
- Avoid blaming the customer.

Output Format:
- Subject line
- Reply body
- Escalation note

Measurable Outputs:
- Clear resolution path
- Policy-safe language
""".strip()
    result = _make_execution_result(best_prompt)

    audit = build_roi_audit(request, result)

    assert audit["workflow_profile"]["id"] == "support_automation"
    assert audit["deployment_mode"] == "shadow"
    assert audit["delta"]["cost_saved_usd"] > 0
    assert audit["delta"]["quality_delta"] >= 0
    assert audit["trust_signals"]["proof_status"] in {"strong", "watch_quality"}
    assert "support" in audit["aha_moment"].lower()


def test_workflow_roi_report_endpoint_aggregates_audited_traces(client, monkeypatch, fake_redis):
    request = PromptRequest(
        raw_prompt="Summarize contract obligations for legal review.",
        workflow_profile="compliance_review",
        deployment_mode="shadow",
        target_mode="architect",
        model_provider="openai",
        model_name="gpt-4o-mini",
        baseline_provider="openai",
        baseline_model_name="gpt-4o",
        domain="legal",
    )
    result = _make_execution_result(
        """
Primary Objective:
Identify obligations, deadlines, and policy risks.

Constraints:
- Quote only facts from the contract.
- Flag ambiguity explicitly.

Output Format:
- Obligations
- Deadlines
- Risks
""".strip()
    )
    audit = build_roi_audit(request, result)

    trace_payload = {
        "trace_id": result.trace_id,
        "user_id": "demo-user",
        "org_id": 1,
        "created_at": time.time(),
        "workflow_profile": audit["workflow_profile"],
        "roi_audit": audit,
        "traffic_type": "partial",
        "trust_assurance": {
            "confidence": {
                "confidence": "medium",
                "based_on": "partial traffic",
                "sample_size": 1,
                "stability": "unstable",
            },
            "deployment": {
                "deploy_recommendation": "cautious_enable",
                "rollback_ready": True,
                "risk_level": "medium",
            },
        },
    }

    fake_redis.kv[f"org:1:trace:{result.trace_id}"] = json.dumps(trace_payload)
    fake_redis.queues["org:1:user_traces:demo-user"] = fake_redis.queues.get("org:1:user_traces:demo-user") or deque()
    fake_redis.queues["org:1:user_traces:demo-user"].appendleft(result.trace_id)

    class _Wrapper:
        def __init__(self, redis):
            self.redis = redis

        async def execute(self, redis_fn, fallback_value=None, timeout=0.3, label="redis_call"):
            try:
                return await redis_fn(self.redis)
            except Exception:
                return fallback_value

    app = client.app
    app.dependency_overrides[observability_router.get_current_user_required] = lambda: "demo-user"
    monkeypatch.setattr(observability_router, "get_redis_wrapper", lambda: _Wrapper(fake_redis))

    response = client.get(
        "/api/observability/workflow-roi-report?workflow_profile=compliance_review",
        headers={"X-Org-ID": "1"},
    )

    app.dependency_overrides.pop(observability_router.get_current_user_required, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["workflow_profile"]["id"] == "compliance_review"
    assert payload["totals"]["audited_requests"] == 1
    assert payload["totals"]["net_savings_usd"] > 0
    assert payload["pilot_readiness"]["status"] in {"insufficient_data", "collect_more_proof", "pilot_ready"}
    assert payload["trust_summary"]["dominant_confidence"] == "medium"
    assert payload["deployment_summary"]["dominant_recommendation"] == "cautious_enable"


def test_observability_trace_endpoint_blocks_cross_tenant_reads(client, monkeypatch, fake_redis):
    trace_payload = {
        "trace_id": "trace-private-1",
        "user_id": "owner-user",
        "org_id": 999,
        "created_at": time.time(),
        "workflow_profile": {"id": "general", "name": "General Workflow"},
        "roi_audit": {"workflow_profile": {"id": "general", "name": "General Workflow"}},
        "events": [],
        "summary": {},
    }
    fake_redis.kv["org:999:trace:trace-private-1"] = json.dumps(trace_payload)

    class _Wrapper:
        def __init__(self, redis):
            self.redis = redis

        async def execute(self, redis_fn, fallback_value=None, timeout=0.3, label="redis_call"):
            try:
                return await redis_fn(self.redis)
            except Exception:
                return fallback_value

    app = client.app
    app.dependency_overrides[observability_router.get_current_user_required] = lambda: "other-user"
    monkeypatch.setattr(observability_router, "get_redis_wrapper", lambda: _Wrapper(fake_redis))

    response = client.get("/api/observability/trace/trace-private-1", headers={"X-Org-ID": "999"})

    app.dependency_overrides.pop(observability_router.get_current_user_required, None)

    assert response.status_code == 403
