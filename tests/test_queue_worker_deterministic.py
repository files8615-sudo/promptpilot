import asyncio
import json

import pytest

from services import observability_trace_store
from services import task_queue, task_store
from workers import arq_worker


@pytest.mark.asyncio
async def test_queue_push_and_worker_handler_deterministic(queue_test_doubles, monkeypatch):
    captured = {}

    class _FakePipeline:
        async def execute(self, request, load_tier="normal"):
            captured["load_tier"] = load_tier
            return {
                "analysis": {"complexity_level": "advanced", "task_type": "analysis"},
                "best_prompt": "deterministic best prompt",
                "mode_compliance": {"compliance_score": 9, "mode_effective": "pro"},
                "predictability_report": {"stability": "high"},
                "compression_report": {"enabled": False, "tokens_before": 50, "tokens_after": 30, "reduction_pct": 40.0},
                "debugger_report": {"load_tier": load_tier, "iterations": 1, "quality_gate_forced": False},
                "timings": {"analyze_ms": 2, "optimize_ms": 4, "evaluate_ms": 3, "finalize_ms": 1, "total_ms": 12},
                "cost_estimate": {
                    "estimated_input_tokens": 50,
                    "estimated_output_tokens": 30,
                    "estimated_cost_usd": 0.001,
                    "service_usage": {"cost_usd": 0.001, "prompt_tokens": 50, "completion_tokens": 30, "cost_inr": 0.08},
                },
                "model_info": {"provider": "groq", "model": "llama-3.1-8b-instant"},
                "scoring_engine": {"total_score": 8},
            }

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(arq_worker, "_pipeline_service", _FakePipeline())
    monkeypatch.setattr(arq_worker, "_persist_result", _noop)
    monkeypatch.setattr(arq_worker, "_record_worker_latency_ms", _noop)
    monkeypatch.setattr(arq_worker, "_record_queue_wait_ms", _noop)
    monkeypatch.setattr(observability_trace_store.shared_state, "get_queue_redis_client", lambda: queue_test_doubles["redis"])

    job_id = "deterministic-job-1"
    org_id = 321
    payload = {
        "job_id": job_id,
        "requested_by": "sub-test-user",
        "org_id": org_id,
        "queue": "fast",
        "created_at": 0.0,
        "request": {
            "raw_prompt": "test deterministic queue",
            "target_mode": "pro",
            "enable_optimization": True,
            "workflow_profile": "support_automation",
            "organization_id": org_id,
            "load_tier": "overloaded",
        },
    }

    await task_queue.enqueue_job("fast", payload, shard_key="test-user")
    await task_store.mark_job_queued(job_id, "fast", org_id=org_id)

    queue_key = task_queue.select_partitioned_queue("fast", "test-user")
    msg = await asyncio.wait_for(queue_test_doubles["queue_client"].pop([queue_key], timeout=0), timeout=0.25)
    assert msg is not None

    _, raw_payload = msg
    popped_payload = json.loads(raw_payload)

    await asyncio.wait_for(arq_worker.process_v2_job(popped_payload), timeout=0.5)

    state = await asyncio.wait_for(task_store.get_job_state(job_id, org_id), timeout=0.25)
    assert state is not None
    assert state["status"] == "completed"
    assert state["result"]["best_prompt"] == "deterministic best prompt"
    assert state["result"]["roi_audit"]["workflow_profile"]["id"] == "support_automation"
    assert state["result"]["trust_assurance"]["confidence"]["confidence"] == "low"
    assert state["result"]["deployment"]["deploy_recommendation"] == "do_not_enable"
    assert captured["load_tier"] == "overloaded"
    trace_raw = queue_test_doubles["redis"].kv.get(f"org:{org_id}:trace:job-deterministic-job-1")
    assert trace_raw is not None
    trace_payload = json.loads(trace_raw)
    assert trace_payload["trust_assurance"]["confidence"]["confidence"] == "low"
    assert trace_payload["traffic_type"] == "real"
    assert queue_test_doubles["redis"].kv.get(f"org:{org_id}:user_stats:sub-test-user") is not None


@pytest.mark.asyncio
async def test_fake_pubsub_publish_subscribe_deterministic(queue_test_doubles):
    redis = queue_test_doubles["redis"]
    pubsub = redis.pubsub()
    await pubsub.subscribe("job_events:org:321:test")

    delivered = await queue_test_doubles["queue_client"].publish("job_events:org:321:test", '{"type":"chunk"}')
    assert delivered == 1

    msg = await asyncio.wait_for(pubsub.get_message(timeout=0.25), timeout=0.5)
    assert msg is not None
    assert msg["channel"] == "job_events:org:321:test"

    await pubsub.unsubscribe("job_events:org:321:test")
    close_fn = getattr(pubsub, "aclose", None) or getattr(pubsub, "close", None)
    if close_fn:
        await close_fn()
