from __future__ import annotations

import json
import logging
from typing import Callable

from starlette.middleware.base import BaseHTTPMiddleware
from fastapi import Request, Response

from services.governance.policy_engine import get_policy_engine
from services.governance.approvals import get_approval_store
from services.governance.classifier import capability_allows
from services.attestation import record_attestation

logger = logging.getLogger(__name__)


class GovernanceMiddleware(BaseHTTPMiddleware):
    """BaseHTTPMiddleware wrapper suitable for FastAPI `add_middleware`.

    Enforces policies on execution requests and creates approval requests when needed.
    """

    def __init__(self, app):
        super().__init__(app)
        self.engine = get_policy_engine()
        self.approvals = get_approval_store()

    async def dispatch(self, request: Request, call_next: Callable):
        path = request.url.path or ''
        if not (path.startswith('/v2/jobs') or path.startswith('/execute')):
            return await call_next(request)

        action = request.headers.get('X-Action')
        capability = request.headers.get('X-Capability')
        body = {}
        try:
            body = await request.json()
            if not action:
                action = body.get('action')
        except Exception:
            pass

        context = {'action': action, 'path': path, 'capability': capability, 'body': body}
        decision = self.engine.evaluate(context)

        execution_id = getattr(request.state, "trace_id", None) or request.headers.get("X-Request-ID") or request.headers.get("X-Trace-ID") or "exec-unknown"
        try:
            await record_attestation(execution_id, {'context': context, 'decision': decision})
        except Exception:
            logger.exception('governance: failed recording attestation')

        if decision['decision'] == 'deny':
            return Response(status_code=403, content=json.dumps({'error': 'action denied', 'matched': decision.get('matched')}))

        if decision['decision'] == 'require_approval':
            req_id = self.approvals.create_request(action or 'unknown', {'path': path, 'body': body})
            return Response(status_code=202, content=json.dumps({'queued_for_approval': True, 'approval_id': req_id}))

        if capability and not capability_allows(capability, action or ''):
            return Response(status_code=403, content=json.dumps({'error': 'capability does not allow action'}))

        return await call_next(request)
