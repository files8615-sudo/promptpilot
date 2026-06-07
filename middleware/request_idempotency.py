"""
Request Idempotency Middleware — Component 2

Extracts X-Client-Request-Id from VS Code extension requests and enforces
unique(user_id, client_request_id) at the energy debit level.

This prevents duplicate energy debits when the extension retries a request
(e.g. reconnects after network drop mid-stream).

Header: X-Client-Request-Id: <uuid>  (set by VS Code extension)

The idempotency key for energy debits becomes: '{user_id}:{client_request_id}'
"""
from __future__ import annotations

import logging
from typing import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

logger = logging.getLogger(__name__)

CLIENT_REQUEST_ID_HEADER = "X-Client-Request-Id"
REQUEST_ID_STATE_KEY = "client_request_id"


class RequestIdempotencyMiddleware(BaseHTTPMiddleware):
    """
    Injects client_request_id into request.state so downstream handlers
    can build deterministic idempotency keys for energy ledger writes.

    Usage in a route:
        request_id = getattr(request.state, "client_request_id", None)
        idem_key = f"{user_id}:{request_id}" if request_id else f"{user_id}:{uuid4()}"
    """

    def __init__(self, app: ASGIApp, enforce_on_paths: list[str] | None = None):
        super().__init__(app)
        # Only enforce on inference/billing paths (not health checks etc.)
        self._enforce_paths = set(enforce_on_paths or [
            "/v1/", "/v2/", "/api/chat", "/api/analyze",
        ])

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        client_request_id = request.headers.get(CLIENT_REQUEST_ID_HEADER)

        if client_request_id:
            # Sanitise — alphanumeric + hyphens only, max 128 chars
            sanitised = "".join(c for c in client_request_id if c.isalnum() or c == "-")[:128]
            request.state.client_request_id = sanitised
            logger.debug("RequestIdempotency: client_request_id=%s path=%s",
                         sanitised, request.url.path)
        else:
            request.state.client_request_id = None
            # Warn only on inference paths
            if any(request.url.path.startswith(p) for p in self._enforce_paths):
                logger.debug(
                    "RequestIdempotency: missing %s header on path=%s — "
                    "deduplication will use server-generated UUID",
                    CLIENT_REQUEST_ID_HEADER, request.url.path,
                )

        return await call_next(request)


def get_client_request_id(request: Request) -> str | None:
    """Helper to extract client_request_id from request state in route handlers."""
    return getattr(request.state, "client_request_id", None)


def build_energy_idempotency_key(user_id: str, request: Request) -> str:
    """
    Build the canonical idempotency key for energy ledger writes.

    Uses client_request_id if provided by the extension, otherwise falls
    back to a server-generated UUID (no deduplication for that call).
    """
    import uuid
    client_id = get_client_request_id(request)
    if client_id:
        return f"{user_id}:{client_id}"
    fallback = str(uuid.uuid4())
    logger.debug("RequestIdempotency: no client_request_id — using fallback key %s", fallback)
    return f"{user_id}:{fallback}"
