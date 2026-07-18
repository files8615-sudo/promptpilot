"""
Privacy Consent Manager

Implements onboarding-based consent model (not per-request):
- AI processing acceptance during signup
- Versioned Privacy Policy/Terms acceptance
- Workspace-level privacy settings
- Enterprise Zero Data Retention mode
- BYOK (Bring Your Own Key) mode
- Provider routing based on privacy policy
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class ConsentRecord:
    """User consent state snapshot."""
    user_id: str
    ai_processing_enabled: bool
    external_ai_enabled: bool
    privacy_policy_version: str
    terms_version: str
    accepted_at: datetime
    workspace_privacy_mode: str  # "standard" | "zero_retention" | "byok"
    byok_enabled: bool
    data_residency: Optional[str] = None  # "US" | "EU" | "APAC"


class ConsentManager:
    """Manages user privacy consent without per-request checks."""

    async def check_ai_processing_allowed(
        self,
        user_id: str,
        workspace_id: Optional[int] = None,
    ) -> tuple[bool, Optional[str]]:
        """
        Check if AI processing is allowed for user/workspace.
        
        Returns:
            (allowed: bool, reason: Optional[str])
        """
        from database.models import AsyncSessionLocal, User
        from sqlalchemy import select

        async with AsyncSessionLocal() as db:
            stmt = select(User).where(User.id == int(user_id))
            result = await db.execute(stmt)
            user = result.scalar_one_or_none()

            if not user:
                return False, "User not found"

            # Check onboarding consent
            if not user.consent_tos:
                return False, "Terms of Service not accepted"

            # Check AI processing consent (opt-in during onboarding)
            if not getattr(user, "consent_ai_processing", True):
                return False, "AI processing consent not granted"

            # Check workspace-level settings if provided
            if workspace_id:
                workspace_mode = await self._get_workspace_privacy_mode(
                    db, workspace_id
                )
                if workspace_mode == "zero_retention":
                    # Zero retention mode: no external AI calls
                    return False, "Workspace in Zero Data Retention mode"

            return True, None

    async def get_consent_record(self, user_id: str) -> Optional[ConsentRecord]:
        """Fetch current consent state."""
        from database.models import AsyncSessionLocal, User
        from sqlalchemy import select

        async with AsyncSessionLocal() as db:
            stmt = select(User).where(User.id == int(user_id))
            result = await db.execute(stmt)
            user = result.scalar_one_or_none()

            if not user:
                return None

            return ConsentRecord(
                user_id=str(user.id),
                ai_processing_enabled=getattr(user, "consent_ai_processing", True),
                external_ai_enabled=getattr(user, "external_ai_enabled", True),
                privacy_policy_version=getattr(
                    user, "privacy_policy_version", "2024-01-01"
                ),
                terms_version=getattr(user, "terms_version", "2024-01-01"),
                accepted_at=user.consent_timestamp or user.created_at,
                workspace_privacy_mode="standard",
                byok_enabled=bool(getattr(user, "byok_api_keys", None)),
                data_residency=None,
            )

    async def update_consent(
        self,
        user_id: str,
        ai_processing_enabled: Optional[bool] = None,
        external_ai_enabled: Optional[bool] = None,
        privacy_policy_version: Optional[str] = None,
        terms_version: Optional[str] = None,
    ) -> None:
        """Update user consent settings."""
        from database.models import AsyncSessionLocal, User
        from sqlalchemy import select

        async with AsyncSessionLocal() as db:
            stmt = select(User).where(User.id == int(user_id)).with_for_update()
            result = await db.execute(stmt)
            user = result.scalar_one_or_none()

            if not user:
                raise ValueError(f"User {user_id} not found")

            if ai_processing_enabled is not None:
                setattr(user, "consent_ai_processing", ai_processing_enabled)

            if external_ai_enabled is not None:
                setattr(user, "external_ai_enabled", external_ai_enabled)

            if privacy_policy_version is not None:
                setattr(user, "privacy_policy_version", privacy_policy_version)
                user.consent_timestamp = datetime.now(timezone.utc).replace(
                    tzinfo=None
                )

            if terms_version is not None:
                setattr(user, "terms_version", terms_version)

            await db.commit()

            logger.info(
                "Consent updated for user=%s ai_processing=%s external_ai=%s",
                user_id[:8],
                ai_processing_enabled,
                external_ai_enabled,
            )

    async def _get_workspace_privacy_mode(
        self, db, workspace_id: int
    ) -> str:
        """Get workspace privacy mode setting."""
        from database.models import Workspace
        from sqlalchemy import select

        stmt = select(Workspace).where(Workspace.id == workspace_id)
        result = await db.execute(stmt)
        workspace = result.scalar_one_or_none()

        if not workspace:
            return "standard"

        return getattr(workspace, "privacy_mode", "standard")


# Singleton
_consent_manager: Optional[ConsentManager] = None


def get_consent_manager() -> ConsentManager:
    """Get or create singleton consent manager."""
    global _consent_manager
    if _consent_manager is None:
        _consent_manager = ConsentManager()
    return _consent_manager
