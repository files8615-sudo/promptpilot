from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from prompt_intelligence_engine.app.api.deps import get_container
from prompt_intelligence_engine.app.api.schemas import HealthResponse, JobStatusResponse, JobSubmissionResponse, OptimizePromptRequest, OptimizePromptResponse
from prompt_intelligence_engine.app.core.container import ApplicationContainer
from prompt_intelligence_engine.app.core.errors import NotFoundError
from prompt_intelligence_engine.app.infrastructure.db.models import PromptRunORM

router = APIRouter(prefix="/v1/intelligence", tags=["prompt-intelligence"])


@router.post("/optimize", response_model=OptimizePromptResponse)
async def optimize_prompt(
    payload: OptimizePromptRequest,
    container: ApplicationContainer = Depends(get_container),
) -> OptimizePromptResponse:
    result = await container.orchestrator.run(payload)
    return OptimizePromptResponse.model_validate(result.model_dump(mode="json"))


@router.post("/jobs", response_model=JobSubmissionResponse)
async def enqueue_prompt_job(
    payload: OptimizePromptRequest,
    container: ApplicationContainer = Depends(get_container),
) -> JobSubmissionResponse:
    job_id = await container.queue.enqueue("optimize_prompt", payload.model_dump(mode="json"))
    return JobSubmissionResponse(job_id=job_id)


@router.get("/jobs/{job_id}", response_model=JobStatusResponse)
async def get_job(job_id: str, container: ApplicationContainer = Depends(get_container)) -> JobStatusResponse:
    payload = await container.queue.get(job_id)
    if payload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return JobStatusResponse(
        job_id=job_id,
        status=str(payload.get("status", "unknown")),
        payload=dict(payload.get("payload", {})),
        result=payload.get("result"),
        error=payload.get("error"),
    )


@router.get("/runs/{request_id}", response_model=OptimizePromptResponse)
async def get_run(request_id: str, container: ApplicationContainer = Depends(get_container)) -> OptimizePromptResponse:
    async with container.session_factory() as session:
        result = await session.execute(select(PromptRunORM).where(PromptRunORM.request_id == request_id))
        record = result.scalar_one_or_none()
        if record is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
        return OptimizePromptResponse.model_validate(
            {
                "request_id": record.request_id,
                "intent": record.intent_json,
                "task_graph": record.task_graph_json,
                "context": record.context_json,
                "prompt_bundle": record.prompt_bundle_json,
                "execution": record.execution_json,
                "evaluation": record.evaluation_json,
                "optimization": record.optimization_json,
                "memory_written": True,
                "timestamp": record.created_at.isoformat(),
            }
        )


@router.get("/health", response_model=HealthResponse)
async def health(container: ApplicationContainer = Depends(get_container)) -> HealthResponse:
    database_status = "up"
    redis_status = "up"
    try:
        async with container.session_factory() as session:
            await session.execute(select(1))
    except Exception:
        database_status = "degraded"

    try:
        await container.cache.connect()
    except Exception:
        redis_status = "degraded"

    return HealthResponse(
        service=container.config.service_name,
        status="ok" if database_status == "up" and redis_status == "up" else "degraded",
        database=database_status,
        redis=redis_status,
    )