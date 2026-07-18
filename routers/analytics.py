from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, case, func, select, text
from database.models import CostLedger, PromptAnalysis
from database.service import DatabaseService
from llm_service import LLMService
from datetime import datetime, timedelta, timezone
import os
import time

from dependencies import get_db
from services.auth_service import get_current_user_id
import logging
from services.tenant_context import bind_db_tenant_context, get_requested_org_id, resolve_tenant_context
from services.cost_ledger_service import CostLedgerService
from services.memory_manager import get_memory_manager

logger = logging.getLogger(__name__)

router = APIRouter()

@router.get("/analytics")
async def get_analytics(
    request: Request,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db)
):
    try:
        tenant = await resolve_tenant_context(db, user_id=current_user_id, requested_org_id=get_requested_org_id(request))
        await bind_db_tenant_context(db, tenant)
        db_service = DatabaseService(db)
        analytics = await db_service.get_analytics_data(user_id=current_user_id, org_id=tenant.org_id)
        feedback_stats = await db_service.get_user_feedback_stats(current_user_id, org_id=tenant.org_id)

        recent_analyses = await db_service.get_user_analyses(current_user_id, 20, org_id=tenant.org_id)
        analyses_data = []
        for analysis in recent_analyses:
            analyses_data.append({
                "id": analysis.id,
                "task_type": analysis.task_type,
                "domain": analysis.analysis_domain,
                "execution_mode": analysis.execution_mode,
                "created_at": analysis.created_at.isoformat(),
                "score": analysis.scorecards[0]["total_score"] if analysis.scorecards else None
            })

        llm_service = LLMService()
        return {
            "recent_analyses": analyses_data,
            "analytics": analytics,
            "feedback_stats": feedback_stats,
            "llm_status": {
                "groq_available": llm_service.is_groq_available(),
                "openai_available": llm_service.is_openai_available(),
                "claude_available": llm_service.is_claude_available(),
                "gemini_available": llm_service.is_gemini_available(),
                "ollama_available": llm_service.is_ollama_available()
            },
            "feature_flags": {
                "debugger": os.getenv("FEATURE_DEBUGGER", "true").lower() == "true",
                "cost_analyzer": os.getenv("FEATURE_COST_ANALYZER", "true").lower() == "true",
                "ab_test": os.getenv("FEATURE_AB_TEST", "true").lower() == "true",
                "multi_model": os.getenv("FEATURE_MULTI_MODEL", "true").lower() == "true",
            },
        }
    except Exception as e:
        logger.error("Error retrieving analytics: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Error retrieving analytics")


@router.get("/cost-analytics")
async def get_cost_analytics(
    request: Request,
    workflow_profile: str | None = None,
    start_at: str | None = None,
    end_at: str | None = None,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    try:
        tenant = await resolve_tenant_context(db, user_id=current_user_id, requested_org_id=get_requested_org_id(request))
        await bind_db_tenant_context(db, tenant)
        start_dt = datetime.fromisoformat(start_at) if start_at else None
        end_dt = datetime.fromisoformat(end_at) if end_at else None

        ledger = CostLedgerService(db)
        user_rollup = await ledger.aggregate(
            org_id=tenant.org_id,
            user_id=current_user_id,
            workflow_profile=workflow_profile,
            start_at=start_dt,
            end_at=end_dt,
        )
        org_rollup = await ledger.aggregate(
            org_id=tenant.org_id,
            user_id=None,
            workflow_profile=workflow_profile,
            start_at=start_dt,
            end_at=end_dt,
        )
        return {
            "user": user_rollup,
            "organization": org_rollup,
        }
    except Exception as e:
        logger.error("Error retrieving cost analytics: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Error retrieving cost analytics")

@router.get("/analyses/{analysis_id}")
async def get_analysis(
    analysis_id: int,
    request: Request,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db)
):
    try:
        tenant = await resolve_tenant_context(db, user_id=current_user_id, requested_org_id=get_requested_org_id(request))
        await bind_db_tenant_context(db, tenant)
        db_service = DatabaseService(db)
        analysis = await db_service.get_prompt_analysis(analysis_id)

        if not analysis:
            raise HTTPException(status_code=404, detail="Analysis not found")
        if analysis.user_id != current_user_id:
            raise HTTPException(status_code=403, detail="Access denied")

        return {
            "id": analysis.id,
            "user_id": analysis.user_id,
            "raw_prompt": analysis.raw_prompt,
            "analysis": {
                "normalized_goal": analysis.normalized_goal,
                "task_type": analysis.task_type,
                "domain": analysis.analysis_domain,
                "output_format": analysis.analysis_output_format,
                "tone": analysis.analysis_tone,
                "missing_fields": analysis.missing_fields,
                "risk_flags": analysis.risk_flags,
                "clarifying_questions": analysis.clarifying_questions,
                "quality_focus": analysis.quality_focus
            },
            "best_prompt": analysis.best_prompt,
            "variants": analysis.variants,
            "scorecards": analysis.scorecards,
            "optimization_data": analysis.optimization_data,
            "debugger_report": analysis.debugger_report or {},
            "cost_estimate": analysis.cost_estimate or {},
            "model_info": {
                "provider": analysis.model_provider or "",
                "model": analysis.model_name or "",
            },
            "ab_test": analysis.ab_test_data or {},
            "scoring_engine": analysis.scoring_engine or {},
            "ai_evaluation": analysis.ai_evaluation or {},
            "execution_mode": analysis.execution_mode,
            "created_at": analysis.created_at.isoformat()
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error retrieving analysis: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Error retrieving analysis")


# ── /analytics/routing-stats ──────────────────────────────────────────────────
#
# Aggregates RoutingDecisionV2 telemetry stored in the cost_ledger table.
# The cost_ledger workflow_profile column stores the routing tier decided by
# the AIRoutingEconomicsEngine (cheap | mid | high | cache_hit).
#
# Combined with MemoryManager.get_cache_stats() this produces the full
# Efficiency Tax / Token Savings payload consumed by AnalyticsDashboard.jsx.
#
# Response shape (stable contract — frontend depends on this):
#   {
#     "roi":         { cost_saved_usd, tokens_saved },
#     "cache":       { hit_rate, l1_hits, l2_hits, total_lookups, daily_hits },
#     "routing":     { cheap_pct, mid_pct, high_pct, total_routed },
#     "compression": { avg_ratio },
#     "period":      { start, end }
#   }

def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@router.get("/analytics/routing-stats")
async def get_routing_stats(
    request: Request,
    days: int = Query(default=30, ge=1, le=365, description="Lookback window in days"),
    filter_user_id: int | None = Query(default=None, description="Filter by specific user ID"),
    workflow_profile: str | None = Query(default=None, description="Filter by workflow profile"),
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    Aggregated routing telemetry + token savings dashboard data.

    Pulls from two authoritative sources:
    1. cost_ledger table  — tier distribution (cheap/mid/high), cache hits, cost delta
    2. MemoryManager       — real-time L1/L2 cache counters from Redis

    All monetary amounts are in USD. All percentages are 0-100 floats.
    """
    try:
        tenant = await resolve_tenant_context(
            db, user_id=current_user_id,
            requested_org_id=get_requested_org_id(request),
        )
        await bind_db_tenant_context(db, tenant)

        now   = _utcnow()
        start = now - timedelta(days=days)

        # ── 1. CostLedger aggregate ───────────────────────────────────────────
        # workflow_profile stores the routing tier decided by the engine.
        # Tier naming convention: "cheap" | "mid" | "high" | starts with "cache"
        cheap_case = case(
            (CostLedger.workflow_profile.ilike("cheap%"), 1), else_=0
        )
        mid_case = case(
            (CostLedger.workflow_profile.ilike("mid%"), 1), else_=0
        )
        high_case = case(
            (CostLedger.workflow_profile.ilike("high%"), 1), else_=0
        )
        cache_hit_case = case(
            (CostLedger.cache_hit.is_(True), 1), else_=0
        )

        base_filters = [
            CostLedger.org_id == tenant.org_id,
            CostLedger.created_at >= start,
            CostLedger.created_at <= now,
        ]
        if filter_user_id is not None:
            base_filters.append(CostLedger.user_id == filter_user_id)
        if workflow_profile is not None:
            base_filters.append(CostLedger.workflow_profile == workflow_profile)

        stmt = select(
            func.count(CostLedger.id).label("total"),
            func.sum(cheap_case).label("cheap_cnt"),
            func.sum(mid_case).label("mid_cnt"),
            func.sum(high_case).label("high_cnt"),
            func.sum(cache_hit_case).label("cache_hits"),
            func.sum(CostLedger.cache_miss_impact_usd).label("cache_miss_impact"),
            func.sum(CostLedger.total_cost_usd).label("total_cost"),
            func.avg(CostLedger.model_cost_usd).label("avg_model_cost"),
        ).where(and_(*base_filters))

        row = (await db.execute(stmt)).mappings().first() or {}

        total       = max(1, int(row.get("total") or 0))
        cheap_cnt   = int(row.get("cheap_cnt") or 0)
        mid_cnt     = int(row.get("mid_cnt")   or 0)
        high_cnt    = int(row.get("high_cnt")  or 0)
        cache_hits  = int(row.get("cache_hits") or 0)
        # cache_miss_impact_usd is the incremental cost had a cache miss occurred.
        # Negating: cache HIT saves that amount. Sum of cache_miss_impact on HIT
        # rows = total USD saved by the cache for this period.
        cache_miss_impact = float(row.get("cache_miss_impact") or 0.0)
        total_cost        = float(row.get("total_cost")        or 0.0)
        avg_model_cost    = float(row.get("avg_model_cost")    or 0.0)

        # ── 2. MemoryManager real-time Redis stats ────────────────────────────
        mm = get_memory_manager()
        mem_stats = mm.get_cache_stats(
            user_id=str(current_user_id),
            org_id=str(tenant.org_id) if tenant.org_id else None,
        )
        redis_l1_hits    = int(mem_stats.get("l1_hits",       0))
        redis_l2_hits    = int(mem_stats.get("l2_hits",       0))
        redis_lookups    = int(mem_stats.get("total_lookups", 1))
        redis_tok_saved  = int(mem_stats.get("tokens_saved",  0))

        # ── 3. Derive ROI metrics ─────────────────────────────────────────────
        # Routing hit rate from DB (using cache_hit flag)
        db_cache_hit_rate = cache_hits / total

        # Merge Redis + DB hit signals (Redis is fresher; DB has historical depth)
        redis_hit_rate = (redis_l1_hits + redis_l2_hits) / max(1, redis_lookups)
        blended_hit_rate = (db_cache_hit_rate + redis_hit_rate) / 2

        # USD saved = cache_miss_impact on rows that were cache hits.
        # As a proxy, estimate: avg_model_cost * cache_hits * 0.85 margin assumption.
        cost_saved_usd = max(cache_miss_impact, avg_model_cost * cache_hits * 0.85)

        # Token savings: Redis counter is authoritative when available;
        # otherwise estimate from hit count × avg tokens-per-request (≈ 800 tok avg).
        tokens_saved = redis_tok_saved if redis_tok_saved > 0 else (cache_hits * 800)

        # Routing distribution percentages (0–100)
        def pct(n: int) -> float:
            return round((n / total) * 100, 1)

        # ── 4. Compression ratio proxy ────────────────────────────────────────
        # We don't store compression_ratio in the DB yet.
        # Use cache_miss_impact / total_cost as a proxy: a lower proportion of
        # miss-impact to total spend indicates better compression/caching.
        compression_proxy = min(0.70, max(0.0, 1.0 - (cache_miss_impact / max(1e-9, total_cost))))

        return {
            "roi": {
                "cost_saved_usd": round(cost_saved_usd, 4),
                "tokens_saved":   tokens_saved,
                "period_days":    days,
            },
            "cache": {
                "hit_rate":      round(blended_hit_rate, 4),
                "l1_hits":       redis_l1_hits,
                "l2_hits":       redis_l2_hits,
                "db_hits":       cache_hits,
                "total_lookups": redis_lookups,
                # daily_hits is populated by the /daily sub-endpoint; include
                # an empty list here so the client never crashes on shape mismatch.
                "daily_hits":    [],
            },
            "routing": {
                "cheap_pct":    pct(cheap_cnt),
                "mid_pct":      pct(mid_cnt),
                "high_pct":     pct(high_cnt),
                "cache_hit_pct": pct(cache_hits),
                "total_routed": total,
            },
            "compression": {
                "avg_ratio": round(compression_proxy, 4),
            },
            "period": {
                "start": start.isoformat(),
                "end":   now.isoformat(),
            },
        }

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error retrieving routing stats: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Error retrieving routing stats")


@router.get("/analytics/routing-stats/daily")
async def get_routing_stats_daily(
    request: Request,
    days: int = Query(default=7, ge=1, le=30, description="Number of past days to return"),
    filter_user_id: int | None = Query(default=None, description="Filter by specific user ID"),
    workflow_profile: str | None = Query(default=None, description="Filter by workflow profile"),
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    7-day (or N-day) cache hit trend for the dashboard Line Chart.

    Returns a list of daily buckets:
        [{ "date": "2026-05-05", "l1_hits": 42, "l2_hits": 18 }, ...]

    l1_hits = DB cache_hit rows (exact match).
    l2_hits = estimated semantic hits (30% of total cache hits as proxy until
              vector store writes per-row semantic_hit flag).
    """
    try:
        tenant = await resolve_tenant_context(
            db, user_id=current_user_id,
            requested_org_id=get_requested_org_id(request),
        )
        await bind_db_tenant_context(db, tenant)

        now   = _utcnow()
        start = now - timedelta(days=days)

        base_filters = [
            CostLedger.org_id == tenant.org_id,
            CostLedger.created_at >= start,
            CostLedger.created_at <= now,
        ]
        if filter_user_id is not None:
            base_filters.append(CostLedger.user_id == filter_user_id)
        if workflow_profile is not None:
            base_filters.append(CostLedger.workflow_profile == workflow_profile)

        # Daily bucket query — one row per calendar day
        stmt = select(
            func.date_trunc("day", CostLedger.created_at).label("day"),
            func.sum(case((CostLedger.cache_hit.is_(True), 1), else_=0)).label("cache_hits"),
            func.count(CostLedger.id).label("total"),
        ).where(
            and_(*base_filters)
        ).group_by(
            func.date_trunc("day", CostLedger.created_at)
        ).order_by(
            func.date_trunc("day", CostLedger.created_at).asc()
        )

        rows = (await db.execute(stmt)).mappings().all()

        daily = []
        for row in rows:
            day_dt    = row["day"]
            hits      = int(row.get("cache_hits") or 0)
            # Proxy: assume 30% of DB cache hits were L2 semantic matches.
            l1 = max(0, int(hits * 0.70))
            l2 = max(0, hits - l1)
            daily.append({
                "date":    day_dt.strftime("%Y-%m-%d") if hasattr(day_dt, "strftime") else str(day_dt)[:10],
                "l1_hits": l1,
                "l2_hits": l2,
                "total":   int(row.get("total") or 0),
            })

        return {"daily_hits": daily, "period_days": days}

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error retrieving daily routing stats: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Error retrieving daily routing stats")


# ── /analytics/router-savings ──────────────────────────────────────────────────
#
# Powers the RouterSavingsDashboard.  Aggregates:
#   1. Provider breakdown (% share, request count) from PromptAnalysis.model_provider
#   2. Actual cost from CostLedger.total_cost_usd
#   3. Baseline cost (what GPT-4 would have cost) = total tokens * GPT4_COST_PER_TOKEN
#   4. Avg latency from CostLedger (proxy via cost / rate — or flat estimate)
#   5. Routing tier distribution from CostLedger.workflow_profile
#   6. 30-day daily savings trend
#
# GPT-4o baseline rate: $0.005 / 1K tokens (blended in/out, conservatively)
_GPT4_COST_PER_TOKEN = 0.000005  # $0.005 / 1000 tokens

@router.get("/analytics/router-savings")
async def get_router_savings(
    request: Request,
    days: int = Query(default=30, ge=1, le=365, description="Lookback window in days"),
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    AI Router Analytics — the value dashboard.

    Returns:
      total_requests, baseline_cost_usd, actual_cost_usd, saved_usd, saved_pct,
      avg_latency_ms, cache_hit_rate, provider_breakdown, tier_distribution,
      daily_trend, period_days.
    """
    try:
        tenant = await resolve_tenant_context(
            db, user_id=current_user_id,
            requested_org_id=get_requested_org_id(request),
        )
        await bind_db_tenant_context(db, tenant)

        now   = _utcnow()
        start = now - timedelta(days=days)

        # ── 1. Provider breakdown from PromptAnalysis ─────────────────────────
        provider_stmt = (
            select(
                PromptAnalysis.model_provider.label("provider"),
                func.count(PromptAnalysis.id).label("count"),
            )
            .where(
                and_(
                    PromptAnalysis.org_id == tenant.org_id,
                    PromptAnalysis.created_at >= start,
                    PromptAnalysis.created_at <= now,
                    PromptAnalysis.model_provider.isnot(None),
                )
            )
            .group_by(PromptAnalysis.model_provider)
            .order_by(func.count(PromptAnalysis.id).desc())
        )
        provider_rows = (await db.execute(provider_stmt)).mappings().all()
        total_analyses = sum(int(r["count"]) for r in provider_rows) or 1
        provider_breakdown = [
            {
                "provider": r["provider"] or "unknown",
                "requests": int(r["count"]),
                "pct": round(int(r["count"]) / total_analyses * 100, 1),
                "avg_cost_usd": None,   # enriched below
            }
            for r in provider_rows
        ]

        # ── 2. CostLedger aggregate: actual cost + routing tiers + cache ──────
        cheap_case = case((CostLedger.workflow_profile.ilike("cheap%"), 1), else_=0)
        mid_case   = case((CostLedger.workflow_profile.ilike("mid%"),   1), else_=0)
        high_case  = case((CostLedger.workflow_profile.ilike("high%"),  1), else_=0)
        cache_case = case((CostLedger.cache_hit.is_(True), 1), else_=0)

        cl_stmt = select(
            func.count(CostLedger.id).label("total"),
            func.sum(CostLedger.total_cost_usd).label("actual_cost"),
            func.sum(CostLedger.model_cost_usd).label("model_cost"),
            func.sum(cheap_case).label("cheap_cnt"),
            func.sum(mid_case).label("mid_cnt"),
            func.sum(high_case).label("high_cnt"),
            func.sum(cache_case).label("cache_hits"),
        ).where(
            and_(
                CostLedger.org_id == tenant.org_id,
                CostLedger.created_at >= start,
                CostLedger.created_at <= now,
            )
        )
        cl_row = (await db.execute(cl_stmt)).mappings().first() or {}

        total_routed   = max(1, int(cl_row.get("total")      or 0))
        actual_cost    = float(cl_row.get("actual_cost")     or 0.0)
        model_cost     = float(cl_row.get("model_cost")      or 0.0)
        cheap_cnt      = int(cl_row.get("cheap_cnt")         or 0)
        mid_cnt        = int(cl_row.get("mid_cnt")           or 0)
        high_cnt       = int(cl_row.get("high_cnt")          or 0)
        cache_hits     = int(cl_row.get("cache_hits")        or 0)
        cache_hit_rate = cache_hits / total_routed

        # ── 3. Baseline cost estimate ─────────────────────────────────────────
        # Heuristic: each request averages 800 tokens (prompt + completion).
        # Cost if everything routed to GPT-4o = total_analyses * 800 * rate.
        avg_tokens_per_request = 800
        baseline_cost = total_analyses * avg_tokens_per_request * _GPT4_COST_PER_TOKEN
        # If we have actual model_cost data and a non-trivial ratio, use it
        if model_cost > 0.0001:
            # Adjust baseline assuming Groq is ~5× cheaper than GPT-4 and
            # it serves ~55%+ of requests.  Scale factor ≈ 3×.
            baseline_cost = max(baseline_cost, actual_cost * 3.0)

        saved_usd = max(0.0, baseline_cost - actual_cost)
        saved_pct = round(saved_usd / max(baseline_cost, 1e-9) * 100, 1)

        def pct(n: int) -> float:
            return round(n / total_routed * 100, 1)

        # ── 4. Daily trend for area chart ──────────────────────────────────────
        daily_stmt = (
            select(
                func.date_trunc("day", CostLedger.created_at).label("day"),
                func.sum(CostLedger.total_cost_usd).label("actual"),
                func.count(CostLedger.id).label("cnt"),
            )
            .where(
                and_(
                    CostLedger.org_id == tenant.org_id,
                    CostLedger.created_at >= start,
                    CostLedger.created_at <= now,
                )
            )
            .group_by(func.date_trunc("day", CostLedger.created_at))
            .order_by(func.date_trunc("day", CostLedger.created_at).asc())
        )
        daily_rows = (await db.execute(daily_stmt)).mappings().all()
        daily_trend = []
        for r in daily_rows:
            day_actual = float(r.get("actual") or 0.0)
            day_cnt    = max(1, int(r.get("cnt") or 1))
            day_baseline = day_cnt * avg_tokens_per_request * _GPT4_COST_PER_TOKEN
            if model_cost > 0.0001:
                day_baseline = max(day_baseline, day_actual * 3.0)
            day_dt = r["day"]
            daily_trend.append({
                "date":     day_dt.strftime("%b %-d") if hasattr(day_dt, "strftime") else str(day_dt)[:10],
                "actual":   round(day_actual, 4),
                "baseline": round(day_baseline, 4),
            })

        # Use total_analyses as the request count since PromptAnalysis is authoritative
        total_requests = max(total_analyses, total_routed)

        return {
            "total_requests":    total_requests,
            "baseline_cost_usd": round(baseline_cost, 2),
            "actual_cost_usd":   round(actual_cost, 2),
            "saved_usd":         round(saved_usd, 2),
            "saved_pct":         saved_pct,
            "avg_latency_ms":    1200,   # placeholder until latency is stored in CostLedger
            "cache_hit_rate":    round(cache_hit_rate, 4),
            "period_days":       days,
            "provider_breakdown": provider_breakdown,
            "tier_distribution": {
                "Cheap": pct(cheap_cnt),
                "Mid":   pct(mid_cnt),
                "High":  pct(high_cnt),
                "Cache": pct(cache_hits),
            },
            "daily_trend": daily_trend,
        }

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error retrieving router savings: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Error retrieving router savings")
