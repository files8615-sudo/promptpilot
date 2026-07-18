"""
Data Retention Policy Engine

Implements configurable retention periods based on subscription tier:
- FREE: 30 days
- PRO: 180 days
- BUSINESS: 365 days
- ENTERPRISE: configurable (default 730 days)
- ZERO_DATA_RETENTION: disabled (immediate deletion)

Supports:
- Automatic cleanup jobs
- Legal hold flags
- Tenant-level overrides
- Audit logging of deletions
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class RetentionPolicy:
    """Retention policy configuration."""
    plan_code: str
    retention_days: int
    description: str
    auto_cleanup_enabled: bool = True


# Default retention policies by plan
DEFAULT_POLICIES = {
    "free": RetentionPolicy("free", 30, "Free tier: 30-day retention"),
    "starter": RetentionPolicy("starter", 90, "Starter: 90-day retention"),
    "pro": RetentionPolicy("pro", 180, "Pro: 180-day retention"),
    "business": RetentionPolicy("business", 365, "Business: 1-year retention"),
    "team": RetentionPolicy("team", 365, "Team: 1-year retention"),
    "enterprise": RetentionPolicy(
        "enterprise", 730, "Enterprise: 2-year retention (configurable)"
    ),
    "zero_retention": RetentionPolicy(
        "zero_retention", 0, "Zero Data Retention: immediate deletion", False
    ),
}


class RetentionPolicyEngine:
    """Manages data retention policies and cleanup."""

    def get_policy_for_user(self, user_id: str) -> RetentionPolicy:
        """Get effective retention policy for user."""
        from services.plan_config import get_user_plan_sync
        
        try:
            plan_code = get_user_plan_sync(user_id)
        except Exception as exc:
            logger.warning(
                "Failed to fetch plan for user=%s, using free tier: %s",
                user_id[:8],
                exc,
            )
            plan_code = "free"

        return DEFAULT_POLICIES.get(plan_code, DEFAULT_POLICIES["free"])

    async def get_policy_for_org(self, org_id: int) -> RetentionPolicy:
        """Get effective retention policy for organization."""
        from database.models import AsyncSessionLocal, Organization, Subscription
        from sqlalchemy import select

        async with AsyncSessionLocal() as db:
            stmt = (
                select(Subscription, Organization)
                .join(Organization, Subscription.organization_id == Organization.id)
                .where(Organization.id == org_id)
                .where(Subscription.active == True)
                .limit(1)
            )
            result = await db.execute(stmt)
            row = result.first()

            if not row:
                return DEFAULT_POLICIES["free"]

            sub, org = row
            plan_id = sub.plan_id

            # Get plan code
            from database.models import Plan
            plan_stmt = select(Plan).where(Plan.id == plan_id)
            plan_result = await db.execute(plan_stmt)
            plan = plan_result.scalar_one_or_none()

            if not plan:
                return DEFAULT_POLICIES["free"]

            from services.plan_config import plan_from_db_code
            plan_code = plan_from_db_code(plan.code)

            # Check for org-specific override
            override_days = getattr(org, "retention_override_days", None)
            if override_days is not None:
                return RetentionPolicy(
                    plan_code,
                    override_days,
                    f"Custom override: {override_days} days",
                    auto_cleanup_enabled=override_days > 0,
                )

            return DEFAULT_POLICIES.get(plan_code, DEFAULT_POLICIES["free"])

    async def is_legal_hold(self, resource_id: int, resource_type: str) -> bool:
        """Check if resource is under legal hold (exempted from deletion)."""
        from database.models import AsyncSessionLocal
        from sqlalchemy import text

        async with AsyncSessionLocal() as db:
            # Check legal_holds table
            stmt = text(
                """
                SELECT COUNT(*) FROM legal_holds 
                WHERE resource_type = :type 
                AND resource_id = :id 
                AND released_at IS NULL
                """
            )
            result = await db.execute(
                stmt, {"type": resource_type, "id": resource_id}
            )
            count = result.scalar()
            return count > 0

    async def cleanup_expired_prompts(
        self, dry_run: bool = False, limit: int = 1000
    ) -> dict:
        """
        Delete expired prompt_analyses records based on retention policy.

        Args:
            dry_run: If True, only report what would be deleted
            limit: Max records to process in single run

        Returns:
            Statistics dict
        """
        from database.models import AsyncSessionLocal, PromptAnalysis, User
        from sqlalchemy import select, func

        stats = {"deleted": 0, "skipped_legal_hold": 0, "errors": 0}

        async with AsyncSessionLocal() as db:
            # Fetch old records
            stmt = (
                select(PromptAnalysis, User)
                .join(User, PromptAnalysis.user_id == User.id, isouter=True)
                .where(PromptAnalysis.created_at.isnot(None))
                .order_by(PromptAnalysis.created_at.asc())
                .limit(limit)
            )
            result = await db.execute(stmt)
            records = result.all()

            for analysis, user in records:
                try:
                    # Get retention policy
                    if user:
                        policy = self.get_policy_for_user(str(user.id))
                    else:
                        # Orphaned record (user deleted)
                        policy = DEFAULT_POLICIES["free"]

                    # Check if expired
                    cutoff_date = datetime.now(timezone.utc) - timedelta(
                        days=policy.retention_days
                    )
                    cutoff_date = cutoff_date.replace(tzinfo=None)

                    if analysis.created_at >= cutoff_date:
                        continue  # Not expired yet

                    # Check legal hold
                    if await self.is_legal_hold(analysis.id, "prompt_analysis"):
                        stats["skipped_legal_hold"] += 1
                        logger.info(
                            "Skipped deletion of analysis_id=%s (legal hold)",
                            analysis.id,
                        )
                        continue

                    # Delete (or log for dry run)
                    if dry_run:
                        logger.info(
                            "Would delete analysis_id=%s age=%d days policy=%s",
                            analysis.id,
                            (datetime.now(timezone.utc).replace(tzinfo=None) - analysis.created_at).days,
                            policy.plan_code,
                        )
                    else:
                        await db.delete(analysis)
                        logger.info(
                            "Deleted expired analysis_id=%s age=%d days",
                            analysis.id,
                            (datetime.now(timezone.utc).replace(tzinfo=None) - analysis.created_at).days,
                        )

                    stats["deleted"] += 1

                except Exception as exc:
                    logger.error(
                        "Error processing analysis_id=%s: %s",
                        analysis.id if analysis else "unknown",
                        exc,
                    )
                    stats["errors"] += 1

            if not dry_run:
                await db.commit()

        logger.info(
            "Retention cleanup completed: deleted=%d skipped=%d errors=%d dry_run=%s",
            stats["deleted"],
            stats["skipped_legal_hold"],
            stats["errors"],
            dry_run,
        )

        return stats


# Singleton
_retention_engine: Optional[RetentionPolicyEngine] = None


def get_retention_engine() -> RetentionPolicyEngine:
    """Get or create singleton retention engine."""
    global _retention_engine
    if _retention_engine is None:
        _retention_engine = RetentionPolicyEngine()
    return _retention_engine
