import sys

with open('workers/arq_worker.py', 'r', encoding='utf-8') as f:
    content = f.read()

# Find the emitted_stream = False which starts the block
start_idx = content.find("    emitted_stream = False")
# The end is emitted_stream = True
end_idx = content.find("        emitted_stream = True", start_idx)

if start_idx == -1 or end_idx == -1:
    print("Could not find boundaries")
    sys.exit(1)

# Include the full line of emitted_stream = True
end_idx = content.find("\n", end_idx)

new_block = """    emitted_stream = False
    try:
        if await is_job_cancellation_requested(job_id, org_id):
            await mark_job_canceled(job_id, org_id)
            return {"success": False, "retryable": False, "error": "job_canceled"}

        request = _build_prompt_request(request_payload)
        load_tier = str(request_payload.get("load_tier") or "normal").lower()
        if load_tier not in {"normal", "degraded", "overloaded"}:
            load_tier = "normal"

        # v2.4.0 FIX-2B: Propagate trace_id and request_id into worker context for distributed tracing
        trace_id = str(request_payload.get("trace_id") or job_payload.get("correlation_id") or f"job-{job_id}")
        request_id = str(request_payload.get("request_id") or trace_id)
        try:
            from services.trace_context import set_trace_id, set_request_id
            set_trace_id(trace_id)
            set_request_id(request_id)
        except Exception:
            pass  # trace context is optional

        result_payload = await asyncio.wait_for(
            _pipeline_service.execute(request, load_tier=load_tier),
            timeout=WORKER_TIMEOUT_SECONDS,
        )
        result_payload["trace_id"] = trace_id
        result_payload["raw_prompt"] = request.raw_prompt
        result_payload["created_at"] = result_payload.get("created_at") or _utcnow_iso()
        result_payload["workflow_profile"] = {"id": request.workflow_profile or "general"}
        result_payload["deployment_mode"] = request.deployment_mode or "optimized"
        roi_audit = build_pipeline_roi_audit(request, result_payload)
        result_payload["workflow_profile"] = roi_audit.get("workflow_profile")
        result_payload["deployment_mode"] = roi_audit.get("deployment_mode")
        result_payload["roi_audit"] = roi_audit
        trust_assurance = await build_trust_assurance(
            prompt_request=request,
            roi_audit=roi_audit,
            user_id=str(job_payload.get("requested_by")) if job_payload.get("requested_by") is not None else None,
            org_id=org_id,
        )
        result_payload["trust_assurance"] = trust_assurance
        for key in ("result", "roi", "confidence", "regression", "deployment", "workflow", "report"):
            result_payload[key] = trust_assurance.get(key)
        result_payload["roi_metrics"] = {
            "tokens_saved": max(
                0,
                int((result_payload.get("compression_report") or {}).get("tokens_before") or 0)
                - int((result_payload.get("compression_report") or {}).get("tokens_after") or 0),
            ),
            "cost_saved_usd": float((roi_audit.get("delta") or {}).get("cost_saved_usd", 0.0)),
            "compression_pct": float((roi_audit.get("delta") or {}).get("compression_pct", 0.0)),
            "actual_cost_usd": float(((result_payload.get("cost_estimate") or {}).get("service_usage") or {}).get("cost_usd") or 0.0),
            "quality_delta": int((roi_audit.get("delta") or {}).get("quality_delta", 0)),
            "control_plane_overhead_ms": int((roi_audit.get("delta") or {}).get("control_plane_overhead_ms", 0)),
        }

        if await is_job_cancellation_requested(job_id, org_id):
            await mark_job_canceled(job_id, org_id)
            return {"success": False, "retryable": False, "error": "job_canceled"}

        analysis = result_payload.get("analysis") or {}
        await append_job_event(
            job_id,
            org_id,
            {
                "type": "analysis",
                "status": "running",
                "analysis": analysis,
                "mode_compliance": result_payload.get("mode_compliance"),
                "predictability_report": result_payload.get("predictability_report"),
                "compression_report": result_payload.get("compression_report"),
            },
        )
        emitted_stream = True"""

new_content = content[:start_idx] + new_block + content[end_idx:]

with open('workers/arq_worker.py', 'w', encoding='utf-8') as f:
    f.write(new_content)

print("Restored successfully")
