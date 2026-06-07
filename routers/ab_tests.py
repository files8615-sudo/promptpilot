from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import List, Dict, Any, Optional

from dependencies import get_db
from services.auth_service import get_current_user_id
from services.authz import require_org_membership
from database.models import ABExperiment, ABExperimentRun
from governance_service import GovernanceService

router = APIRouter(prefix="/ab-tests", tags=["ab-tests"])

class ABExperimentRequest(BaseModel):
    name: str
    variants: List[Dict[str, Any]]
    organization_id: Optional[int] = None

class ABRunRequest(BaseModel):
    variant_name: str
    score: float
    latency_ms: int = 0
    cost_inr: float = 0


async def _get_owned_experiment_or_403(db: AsyncSession, experiment_id: int, current_user_id: int) -> ABExperiment:
    experiment = await GovernanceService(db).get_ab_experiment(experiment_id)
    if not experiment:
        raise HTTPException(status_code=404, detail="Experiment not found")
    if experiment.user_id != current_user_id:
        raise HTTPException(status_code=403, detail="Access denied")
    return experiment

@router.post("")
async def create_ab_test(
    payload: ABExperimentRequest,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    if payload.organization_id is not None:
        await require_org_membership(db, current_user_id, payload.organization_id, minimum_role="member")
    exp = await GovernanceService(db).create_ab_experiment(
        user_id=current_user_id,
        name=payload.name,
        variants=payload.variants,
        organization_id=payload.organization_id,
    )
    return {"id": exp.id, "status": exp.status, "name": exp.name}

@router.get("/user")
async def get_user_experiments(
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    experiments_result = await db.execute(select(ABExperiment).filter_by(user_id=current_user_id))
    experiments = experiments_result.scalars().all()
    experiment_ids = [exp.id for exp in experiments]
    runs_by_experiment = {}
    if experiment_ids:
        runs_result = await db.execute(select(ABExperimentRun).where(ABExperimentRun.experiment_id.in_(experiment_ids)))
        all_runs = runs_result.scalars().all()
        for run in all_runs:
            runs_by_experiment.setdefault(run.experiment_id, []).append(run)
    result = []
    for exp in experiments:
        runs = runs_by_experiment.get(exp.id, [])
        avg_score = sum(r.score for r in runs) / len(runs) if runs else 0
        ranked = sorted(
            [
                {
                    "name": r.variant_name,
                    "weighted_score": round((r.score * 10.0) - min(2.0, (r.latency_ms or 0) / 2000.0) - min(2.0, r.cost_inr or 0), 2),
                }
                for r in runs
            ],
            key=lambda x: x["weighted_score"],
            reverse=True,
        )[:3]
        for idx, item in enumerate(ranked, start=1):
            item["rank"] = idx
        result.append({
            "id": exp.id,
            "name": exp.name,
            "status": exp.status,
            "winner_variant": exp.winner_variant,
            "avg_score": avg_score,
            "created_at": exp.created_at.isoformat(),
            "variants_ranked": ranked,
        })
    return result

@router.post("/{experiment_id}/runs")
async def add_ab_run(
    experiment_id: int,
    payload: ABRunRequest,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    await _get_owned_experiment_or_403(db, experiment_id, current_user_id)
    run = await GovernanceService(db).add_ab_run(
        experiment_id=experiment_id,
        variant_name=payload.variant_name,
        score=payload.score,
        latency_ms=payload.latency_ms,
        cost_inr=payload.cost_inr,
    )
    return {"run_id": run.id}

@router.post("/{experiment_id}/complete")
async def complete_ab_test(
    experiment_id: int,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    await _get_owned_experiment_or_403(db, experiment_id, current_user_id)
    exp = await GovernanceService(db).complete_ab_experiment(experiment_id)
    return {"id": exp.id, "winner_variant": exp.winner_variant, "significance": exp.significance}

@router.get("/{experiment_id}/report")
async def ab_test_report(
    experiment_id: int,
    current_user_id: int = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    exp = await _get_owned_experiment_or_403(db, experiment_id, current_user_id)
    runs_result = await db.execute(select(ABExperimentRun).filter_by(experiment_id=experiment_id))
    runs = runs_result.scalars().all()
    ranked = sorted(
        [
            {
                "name": r.variant_name,
                "score": r.score,
                "weighted_score": round((r.score * 10.0) - min(2.0, (r.latency_ms or 0) / 2000.0) - min(2.0, r.cost_inr or 0), 2),
            }
            for r in runs
        ],
        key=lambda x: x["weighted_score"],
        reverse=True,
    )[:3]
    for idx, item in enumerate(ranked, start=1):
        item["rank"] = idx
    winner_rationale = "Winner selected by weighted score across quality, latency, and cost."
    return {
        "experiment": {
            "id": exp.id if exp else None,
            "name": exp.name if exp else "",
            "status": exp.status if exp else "unknown",
            "winner_variant": exp.winner_variant if exp else "",
            "significance": exp.significance if exp else {},
            "winner_rationale": winner_rationale,
        },
        "variants_ranked": ranked,
        "runs": [
            {"id": r.id, "variant_name": r.variant_name, "score": r.score, "latency_ms": r.latency_ms, "cost_inr": r.cost_inr}
            for r in runs
        ],
    }
