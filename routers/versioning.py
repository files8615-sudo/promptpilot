"""
Versioning & Compliance API Router
===================================
Exposes endpoints for:
  - Viewing prompt execution history (versioned snapshots)
  - Retrieving a specific version by hash
  - Replaying a past execution with identical parameters
  - Viewing compliance reports for past executions
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, cast, Date
from typing import Optional, List
from datetime import datetime
from pydantic import BaseModel, Field
import logging

from database.models import PromptVersion, PromptFeedback, AsyncSessionLocal
from services.auth_service import get_current_user_id
from services.versioning_service import get_versioning_service
from services.compliance_engine import get_compliance_engine
from dependencies import get_db

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Versioning & Compliance"])


# ──────────────────────────────────────────────
# VERSION HISTORY
# ──────────────────────────────────────────────

@router.get("/versions")
async def list_versions(
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(20, ge=1, le=100, description="Results per page"),
    model_name: Optional[str] = Query(None, description="Filter by model name"),
    current_user_id: int = Depends(get_current_user_id),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
):
    """
    List paginated prompt execution history.
    Returns version snapshots ordered by most recent first.
    """
    tenant_id = getattr(request.state, "tenant_id", None)
    query = select(PromptVersion).order_by(PromptVersion.created_at.desc())
    if tenant_id is not None:
        query = query.where(PromptVersion.org_id == tenant_id)

    if model_name:
        query = query.filter(PromptVersion.model_name == model_name)

    # Count total for pagination metadata
    count_query = select(func.count()).select_from(PromptVersion)
    if tenant_id is not None:
        count_query = count_query.where(PromptVersion.org_id == tenant_id)
    if model_name:
        count_query = count_query.filter(PromptVersion.model_name == model_name)

    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    # Apply pagination
    offset = (page - 1) * page_size
    query = query.offset(offset).limit(page_size)

    result = await db.execute(query)
    versions = result.scalars().all()

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, -(-total // page_size)),  # ceil division
        "versions": [
            {
                "version_hash": v.version_hash,
                "raw_prompt": v.raw_prompt[:120] + ("..." if len(v.raw_prompt) > 120 else ""),
                "best_prompt": (v.best_prompt or "")[:120] + ("..." if v.best_prompt and len(v.best_prompt) > 120 else ""),
                "model_name": v.model_name,
                "provider": v.provider,
                "latency_ms": v.latency_ms,
                "total_tokens": v.total_tokens,
                "created_at": v.created_at.isoformat() if v.created_at else None,
            }
            for v in versions
        ],
    }


# ──────────────────────────────────────────────
# SINGLE VERSION DETAIL
# ──────────────────────────────────────────────

@router.get("/versions/{version_hash}")
async def get_version(
    version_hash: str,
    request: Request,
    current_user_id: int = Depends(get_current_user_id),
):
    """
    Retrieve the full snapshot of a specific prompt execution by its version hash.
    Includes the original prompt, configuration, result, and metadata.
    """
    vs = get_versioning_service()
    tenant_id = getattr(request.state, "tenant_id", None)
    version_data = await vs.get_version(version_hash, org_id=tenant_id)

    if not version_data:
        raise HTTPException(status_code=404, detail=f"Version '{version_hash[:12]}...' not found")

    return {
        "status": "found",
        "version": version_data,
    }


# ──────────────────────────────────────────────
# REPLAY EXECUTION
# ──────────────────────────────────────────────

@router.post("/versions/{version_hash}/replay")
async def replay_version(
    version_hash: str,
    request: Request,
    current_user_id: int = Depends(get_current_user_id),
):
    """
    Re-execute a previous prompt using its exact stored configuration.
    Useful for debugging, regression testing, or verifying output stability.
    
    Note: LLM outputs may vary slightly unless the model supports seed-based
    determinism. The configuration (model, temperature, provider) will be identical.
    """
    vs = get_versioning_service()
    tenant_id = getattr(request.state, "tenant_id", None)

    # Verify the version exists before replaying
    version_data = await vs.get_version(version_hash, org_id=tenant_id)
    if not version_data:
        raise HTTPException(status_code=404, detail=f"Version '{version_hash[:12]}...' not found")

    try:
        replay_result = await vs.replay_version(version_hash)
        if replay_result is None:
            raise HTTPException(status_code=500, detail="Replay execution returned no result")

        return {
            "status": "replayed",
            "original_version": version_hash,
            "replay_result": {
                "best_prompt": replay_result.best_prompt,
                "compliance_report": replay_result.compliance_report,
                "version_id": replay_result.version_id,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Replay failed for version %s: %s", version_hash[:12], e, exc_info=True)
        raise HTTPException(status_code=500, detail="Replay execution failed. Check server logs.")


# ──────────────────────────────────────────────
# COMPLIANCE REPORT FOR A VERSION
# ──────────────────────────────────────────────

@router.get("/versions/{version_hash}/compliance")
async def get_compliance_report(
    version_hash: str,
    current_user_id: int = Depends(get_current_user_id),
):
    """
    Retrieve the compliance report for a specific version.
    Shows PII detections, safety violations, and rewrite reasons.
    """
    vs = get_versioning_service()
    version_data = await vs.get_version(version_hash)

    if not version_data:
        raise HTTPException(status_code=404, detail=f"Version '{version_hash[:12]}...' not found")

    # Extract compliance report from the stored result snapshot
    result_snapshot = version_data.get("result", {})
    compliance_report = result_snapshot.get("compliance_report")

    if compliance_report is None:
        return {
            "status": "no_report",
            "message": "No compliance report was generated for this version. "
                       "This may be a version created before the compliance engine was enabled.",
            "version_hash": version_hash,
        }

    return {
        "status": "found",
        "version_hash": version_hash,
        "raw_prompt_preview": version_data["raw_prompt"][:200],
        "compliance_report": compliance_report,
        "created_at": version_data.get("created_at"),
    }


# ──────────────────────────────────────────────
# COMPLIANCE SCAN (ad-hoc, no execution)
# ──────────────────────────────────────────────

@router.post("/compliance/scan")
async def scan_prompt(
    prompt: str = Query(..., min_length=1, max_length=8000, description="The prompt text to scan"),
    current_user_id: int = Depends(get_current_user_id),
):
    """
    Run the compliance engine on a prompt without executing it.
    Returns PII detections, safety issues, and the sanitized version.
    Useful for previewing what the engine would do before submission.
    """
    engine = get_compliance_engine()
    result = await engine.process(prompt)

    return {
        "is_modified": result.is_modified,
        "original_snippet": result.original_input[:200] + ("..." if len(result.original_input) > 200 else ""),
        "sanitized_prompt": result.modified_input,
        "issues": result.issues,
        "reasons": result.reasons,
    }


# ──────────────────────────────────────────────
# VERSION COMPARISON (diff two versions)
# ──────────────────────────────────────────────

@router.get("/versions/compare")
async def compare_versions(
    hash_a: str = Query(..., description="First version hash"),
    hash_b: str = Query(..., description="Second version hash"),
    current_user_id: int = Depends(get_current_user_id),
):
    """
    Compare two version snapshots side-by-side.
    Useful for A/B analysis or debugging prompt drift.
    """
    vs = get_versioning_service()
    version_a = await vs.get_version(hash_a)
    version_b = await vs.get_version(hash_b)

    if not version_a:
        raise HTTPException(status_code=404, detail=f"Version A '{hash_a[:12]}...' not found")
    if not version_b:
        raise HTTPException(status_code=404, detail=f"Version B '{hash_b[:12]}...' not found")

    return {
        "version_a": {
            "hash": hash_a,
            "raw_prompt": version_a["raw_prompt"],
            "best_prompt": version_a["best_prompt"],
            "config": version_a["config"],
            "created_at": version_a["created_at"],
        },
        "version_b": {
            "hash": hash_b,
            "raw_prompt": version_b["raw_prompt"],
            "best_prompt": version_b["best_prompt"],
            "config": version_b["config"],
            "created_at": version_b["created_at"],
        },
        "diff": {
            "prompt_changed": version_a["raw_prompt"] != version_b["raw_prompt"],
            "config_changed": version_a["config"] != version_b["config"],
            "output_changed": version_a["best_prompt"] != version_b["best_prompt"],
        },
    }


# ──────────────────────────────────────────────
# HITL FEEDBACK (Thumbs Up / Down)
# ──────────────────────────────────────────────

class FeedbackRequest(BaseModel):
    version_id: str = Field(..., min_length=1, max_length=64)
    rating: str = Field(..., pattern="^(up|down)$")
    trace_id: Optional[str] = None
    comment: Optional[str] = Field(None, max_length=1000)


@router.post("/feedback")
async def submit_feedback(
    body: FeedbackRequest,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Submit thumbs up/down feedback for a prompt version."""
    fb = PromptFeedback(
        version_id=body.version_id,
        trace_id=body.trace_id,
        user_id=str(current_user_id),
        rating=body.rating,
        comment=body.comment,
    )
    db.add(fb)
    await db.commit()
    logger.info("feedback: %s on version=%s by user=%s", body.rating, body.version_id[:12], current_user_id)

    # System 3: Record failures in the Failure Store for self-correction
    failure_recorded = False
    if body.rating == "down":
        try:
            from services.failure_store import get_failure_store
            _fs = get_failure_store()
            # Retrieve the original prompt from the version
            vs = get_versioning_service()
            version_data = await vs.get_version(body.version_id)
            raw_prompt = version_data.get("raw_prompt", "") if version_data else ""
            if raw_prompt:
                await _fs.record_failure(
                    raw_prompt=raw_prompt,
                    version_id=body.version_id,
                    user_id=str(current_user_id),
                    metadata={"comment": body.comment or "", "trace_id": body.trace_id or ""},
                )
                failure_recorded = True
                logger.info("failure_store: recorded failure for version=%s", body.version_id[:12])
        except Exception as e:
            logger.debug("failure_store record skipped: %s", e)

    return {
        "status": "recorded",
        "rating": body.rating,
        "version_id": body.version_id,
        "failure_stored": failure_recorded,
    }


@router.get("/feedback/stats")
async def feedback_stats(
    days: int = Query(30, ge=1, le=365),
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """Aggregate feedback stats: total up/down counts and per-day breakdown."""
    from datetime import timedelta
    cutoff = datetime.utcnow() - timedelta(days=days)

    # Totals
    total_q = select(
        PromptFeedback.rating,
        func.count().label("cnt"),
    ).where(PromptFeedback.created_at >= cutoff).group_by(PromptFeedback.rating)
    result = await db.execute(total_q)
    totals = {row.rating: row.cnt for row in result.all()}

    # Daily breakdown
    daily_q = select(
        cast(PromptFeedback.created_at, Date).label("day"),
        PromptFeedback.rating,
        func.count().label("cnt"),
    ).where(PromptFeedback.created_at >= cutoff).group_by("day", PromptFeedback.rating).order_by("day")
    daily_result = await db.execute(daily_q)
    daily = {}
    for row in daily_result.all():
        d = str(row.day)
        if d not in daily:
            daily[d] = {"up": 0, "down": 0}
        daily[d][row.rating] = row.cnt

    return {"totals": totals, "daily": daily, "days": days}


# ──────────────────────────────────────────────
# SAFETY TREND (Drift Monitoring)
# ──────────────────────────────────────────────

@router.get("/safety-trend")
async def safety_trend(
    days: int = Query(30, ge=1, le=365),
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    Return daily average output_safety risk scores for drift monitoring.
    Data is extracted from the result_snapshot JSON in prompt_versions.
    """
    from datetime import timedelta
    cutoff = datetime.utcnow() - timedelta(days=days)

    q = select(PromptVersion).where(PromptVersion.created_at >= cutoff).order_by(PromptVersion.created_at)
    result = await db.execute(q)
    versions = result.scalars().all()

    daily_scores: dict = {}
    for v in versions:
        snap = v.result_snapshot or {}
        safety = (snap.get("compliance_report") or {}).get("output_safety")
        if not safety or "risk_score" not in safety:
            continue
        day = v.created_at.strftime("%Y-%m-%d") if v.created_at else "unknown"
        if day not in daily_scores:
            daily_scores[day] = {"scores": [], "blocked": 0}
        daily_scores[day]["scores"].append(safety["risk_score"])
        if safety.get("blocked"):
            daily_scores[day]["blocked"] += 1

    trend = []
    for day in sorted(daily_scores.keys()):
        scores = daily_scores[day]["scores"]
        trend.append({
            "date": day,
            "avg_risk": round(sum(scores) / len(scores), 4),
            "max_risk": round(max(scores), 4),
            "count": len(scores),
            "blocked": daily_scores[day]["blocked"],
        })

    return {"trend": trend, "days": days}


# ──────────────────────────────────────────────
# COST ANALYTICS
# ──────────────────────────────────────────────

@router.get("/cost-analytics")
async def cost_analytics(
    days: int = Query(30, ge=1, le=365),
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    Cost breakdown per model, per day.
    Reads cost_estimate from result_snapshot JSON stored in prompt_versions.
    """
    from datetime import timedelta
    cutoff = datetime.utcnow() - timedelta(days=days)

    q = select(PromptVersion).where(PromptVersion.created_at >= cutoff).order_by(PromptVersion.created_at)
    result = await db.execute(q)
    versions = result.scalars().all()

    by_model: dict = {}
    by_day: dict = {}
    total_cost = 0.0
    total_tokens = 0

    for v in versions:
        snap = v.result_snapshot or {}
        cost_est = snap.get("cost_estimate") or {}
        cost = cost_est.get("estimated_cost_usd", 0.0)
        tokens = v.total_tokens or 0
        model = v.model_name or "unknown"
        day = v.created_at.strftime("%Y-%m-%d") if v.created_at else "unknown"

        total_cost += cost
        total_tokens += tokens

        if model not in by_model:
            by_model[model] = {"cost": 0.0, "tokens": 0, "count": 0}
        by_model[model]["cost"] += cost
        by_model[model]["tokens"] += tokens
        by_model[model]["count"] += 1

        if day not in by_day:
            by_day[day] = {"cost": 0.0, "tokens": 0, "count": 0}
        by_day[day]["cost"] += cost
        by_day[day]["tokens"] += tokens
        by_day[day]["count"] += 1

    # Round floats
    for v in by_model.values():
        v["cost"] = round(v["cost"], 6)
    for v in by_day.values():
        v["cost"] = round(v["cost"], 6)

    return {
        "total_cost_usd": round(total_cost, 6),
        "total_tokens": total_tokens,
        "total_versions": len(versions),
        "by_model": by_model,
        "by_day": dict(sorted(by_day.items())),
        "days": days,
    }


# ──────────────────────────────────────────────
# FAILURE STORE STATS
# ──────────────────────────────────────────────

@router.get("/failure-store/stats")
async def failure_store_stats(
    current_user_id: int = Depends(get_current_user_id),
):
    """Return failure store corpus stats for observability."""
    from services.failure_store import get_failure_store
    fs = get_failure_store()
    return fs.stats()


# ──────────────────────────────────────────────
# GOLDEN DATASET AUDIT
# ──────────────────────────────────────────────

@router.get("/golden-audit")
async def golden_audit_stats(
    current_user_id: int = Depends(get_current_user_id),
):
    """Return golden dataset guard stats."""
    from services.golden_dataset import get_golden_guard
    guard = get_golden_guard()
    return guard.stats()


@router.post("/golden-audit/run")
async def run_golden_audit(
    category: Optional[str] = Query(None, description="Filter by category"),
    current_user_id: int = Depends(get_current_user_id),
):
    """
    Run the golden dataset through the pipeline to check for regressions.
    Returns pass/fail with regression details.
    """
    from services.golden_dataset import get_golden_guard
    guard = get_golden_guard()

    # Simple evaluator: check if the prompt keywords are preserved
    async def _keyword_eval(raw_prompt: str) -> float:
        prompts = guard.get_prompts()
        match = next((p for p in prompts if p.raw_prompt == raw_prompt), None)
        if not match:
            return 50.0
        # Score based on keyword presence in a simple heuristic composition
        from services.analyzer import HeuristicPromptAnalyzer
        from services.composer import PromptComposer
        from domain.models import PromptRequest, PromptAnalysis
        req = PromptRequest(raw_prompt=raw_prompt, domain=match.domain)
        analyzer = HeuristicPromptAnalyzer()
        analysis = analyzer.analyze(req)
        composer = PromptComposer()
        composed = composer.compose_best_prompt(req, analysis)
        # Score: percentage of expected keywords found in composed prompt
        found = sum(1 for kw in match.expected_keywords if kw.lower() in composed.lower())
        keyword_score = (found / max(len(match.expected_keywords), 1)) * 100
        return keyword_score

    result = await guard.audit(_keyword_eval, category=category)
    return result.summary


# ──────────────────────────────────────────────
# TRIAGE STATS
# ──────────────────────────────────────────────

@router.get("/triage/preview")
async def triage_preview(
    prompt: str = Query(..., min_length=1, max_length=8000),
    mode: str = Query("auto"),
    tradeoff: str = Query("auto"),
    domain: str = Query(""),
    current_user_id: int = Depends(get_current_user_id),
):
    """
    Preview the triage router's ExecutionPlan for a given prompt.
    Does NOT execute the pipeline -- just shows what would happen.
    """
    from services.triage_router import get_triage_router
    router_instance = get_triage_router()
    plan = router_instance.triage(
        raw_prompt=prompt,
        mode=mode,
        tradeoff_mode=tradeoff,
        domain=domain,
    )
    return plan.summary
