"""
Response Schema Validation Middleware
========================================
Enforces that all /analyze-prompt responses strictly conform to
UnifiedAnalysisResponse. Rejects malformed responses before they
leave the backend, ensuring zero schema drift across clients.

BEHAVIOR:
  - Intercepts responses from /analyze-prompt* paths
  - Validates against UnifiedAnalysisResponse Pydantic model
  - On validation failure: logs violation, returns 500 with structured error
  - Non-analyze-prompt paths are passed through unchanged

USAGE:
  In main.py startup:
    app.add_middleware(ResponseSchemaMiddleware)

OBSERVABILITY:
  - Prometheus counter: response_schema_violations_total
  - Log: SCHEMA_VIOLATION with tenant_id, trace_id, validation_errors
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

# Prometheus counter (graceful import)
try:
    from prometheus_client import Counter as _Counter
    SCHEMA_VIOLATIONS = _Counter(
        "response_schema_violations_total",
        "Total response schema validation failures",
        ["path", "tenant_id"],
    )
    RESPONSES_VALIDATED = _Counter(
        "response_schema_validated_total",
        "Total responses successfully validated against UnifiedAnalysisResponse",
    )
except Exception:
    class _NoopCounter:
        def labels(self, **_): return self
        def inc(self): pass
    SCHEMA_VIOLATIONS = _NoopCounter()
    RESPONSES_VALIDATED = _NoopCounter()

# Paths that require UnifiedAnalysisResponse validation
_VALIDATED_PATHS = {"/analyze-prompt", "/suggest-prompts"}


class ResponseSchemaMiddleware(BaseHTTPMiddleware):
    """
    Intercept API responses and validate against UnifiedAnalysisResponse.
    Only activates for paths in _VALIDATED_PATHS.
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        # Fast-path: skip non-analysis routes
        path = request.url.path
        should_validate = any(path.startswith(p) for p in _VALIDATED_PATHS)

        if not should_validate:
            return await call_next(request)

        # Buffer the response body
        response = await call_next(request)

        # Only validate 2xx JSON responses
        content_type = response.headers.get("content-type", "")
        if response.status_code >= 300 or "application/json" not in content_type:
            return response

        body_bytes = b""
        async for chunk in response.body_iterator:
            body_bytes += chunk if isinstance(chunk, bytes) else chunk.encode()

        # Parse and validate
        tenant_id = str(getattr(request.state, "tenant_id", "unknown"))
        trace_id = "unknown"
        try:
            data = json.loads(body_bytes)
            trace_id = str(data.get("trace_id") or data.get("request_id") or "unknown")
        except (json.JSONDecodeError, Exception):
            # Can't parse -> log and pass through unchanged
            logger.warning(
                "SCHEMA_VALIDATION: could not parse JSON body for path=%s", path
            )
            return Response(
                content=body_bytes,
                status_code=response.status_code,
                headers=dict(response.headers),
                media_type=content_type,
            )

        violation = _validate_response(data)
        if violation:
            SCHEMA_VIOLATIONS.labels(path=path, tenant_id=tenant_id).inc()
            logger.error(
                "SCHEMA_VIOLATION tenant=%s trace_id=%s path=%s errors=%s",
                tenant_id, trace_id, path, violation,
            )
            # Fail-fast: return structured error instead of malformed response
            return JSONResponse(
                status_code=500,
                content={
                    "error": "SCHEMA_VIOLATION",
                    "message": "Response failed internal schema validation",
                    "trace_id": trace_id,
                    "violations": violation[:5],  # cap to avoid info leak
                },
            )

        RESPONSES_VALIDATED.inc()
        return Response(
            content=body_bytes,
            status_code=response.status_code,
            headers=dict(response.headers),
            media_type=content_type,
        )


def _validate_response(data: Any) -> list[str]:
    """
    Validate data against UnifiedAnalysisResponse.
    Returns list of violation strings (empty = valid).
    """
    try:
        from schemas.unified_response import UnifiedAnalysisResponse
        UnifiedAnalysisResponse(**data)
        return []
    except Exception as exc:
        # Extract field-level errors from Pydantic
        try:
            errors = exc.errors()
            return [
                f"{'.'.join(str(loc) for loc in e['loc'])}: {e['msg']}"
                for e in errors[:10]
            ]
        except AttributeError:
            return [str(exc)[:200]]


def validate_response_schema(response_data: dict[str, Any]) -> tuple[bool, list[str]]:
    """
    Standalone validator for use in endpoint handlers.

    Usage:
        ok, errors = validate_response_schema(payload)
        if not ok:
            logger.error("schema violation: %s", errors)

    Returns: (is_valid, list_of_violation_strings)
    """
    violations = _validate_response(response_data)
    return len(violations) == 0, violations
