from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from prompt_intelligence_engine.app.api.routes import router as prompt_router
from prompt_intelligence_engine.app.api.pipeline import router as pipeline_router
from prompt_intelligence_engine.app.bootstrap import build_container
from prompt_intelligence_engine.app.core.config import get_config
from prompt_intelligence_engine.app.core.errors import ApplicationError, ConfigurationError, NotFoundError, ProviderError
from prompt_intelligence_engine.app.core.logging import configure_logging, get_logger
from middleware.tracing import TracingMiddleware
from middleware.tenant import TenantMiddleware
import metrics as telemetry_metrics


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = get_config()
    configure_logging(config.log_level)
    logger = get_logger("prompt-intelligence")
    container = await build_container(config)
    app.state.container = container
    app.state.logger = logger
    try:
        yield
    finally:
        await container.cache.close()
        await container.queue.close()
        await container.engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Prompt Intelligence Engine",
        version="1.0.0",
        lifespan=lifespan,
    )
    # Observability middleware
    app.add_middleware(TracingMiddleware)
    app.add_middleware(TenantMiddleware)
    from middleware.budget import BudgetMiddleware as _BudgetMiddleware
    app.add_middleware(_BudgetMiddleware)
    app.include_router(prompt_router)
    app.include_router(pipeline_router)

    @app.exception_handler(ApplicationError)
    async def application_error_handler(_: Request, exc: ApplicationError):
        status_code = 400
        if isinstance(exc, (ProviderError, ConfigurationError)):
            status_code = 503
        if isinstance(exc, NotFoundError):
            status_code = 404
        return JSONResponse(status_code=status_code, content={"detail": str(exc), "type": exc.__class__.__name__})

    @app.get("/metrics")
    async def metrics():
        return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/internal/metrics", include_in_schema=False)
    async def internal_metrics():
        data, content_type = telemetry_metrics.metrics_endpoint()
        return PlainTextResponse(data, media_type=content_type)

    @app.get("/ready")
    async def ready(request: Request):
        container = request.app.state.container
        async with container.session_factory() as session:
            await session.execute(text("SELECT 1"))
        return {"status": "ready"}

    return app


app = create_app()