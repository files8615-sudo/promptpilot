"""Authentication and user resolution helpers for the prompts router."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Optional

from auth import verify_token
from governance_service import GovernanceService
import shared_state

logger = logging.getLogger(__name__)

MAX_ACTIVE_JOBS_PER_USER = int(os.getenv("MAX_ACTIVE_JOBS_PER_USER", "8"))


async def _subject_from_token(token: str | None) -> Optional[str]:
    if not token:
        return None
    try:
        decoded = verify_token(token)
        return decoded.get("sub")
    except Exception:
        return None


async def _resolve_user_id_and_quota(
    subject: Optional[str],
    organization_id: Optional[int] = None,
    request_id: Optional[str] = None,
    estimated_cost_inr: float = 0.0,
    estimated_prompt_tokens: int = 0,
) -> Optional[int]:
    from services.auth_service import resolve_local_user_id_from_sub

    if not subject:
        return None

    from database.models import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        user_id = await resolve_local_user_id_from_sub(db, subject)
        if user_id is None:
            return None
        governance = GovernanceService(db)
        await governance.consume_prompt(
            user_id,
            request_id=request_id,
            prompt_tokens=estimated_prompt_tokens,
            output_tokens=0,
            cost_inr=estimated_cost_inr,
            organization_id=organization_id,
        )
        return user_id
