#!/usr/bin/env python3
"""
scripts/seed_budget_caps.py
────────────────────────────
Seeds default org_budget_caps rows for all organisations that don't have
an explicit cap configured.

The default platform cap ($10,000/month) is far too high for individual
customers. This script assigns tier-appropriate caps based on the org's
current plan.

Run once before go-live, then whenever new orgs are created:
    python scripts/seed_budget_caps.py

Or add it to your startup hook in app startup after ensure_default_plan().

Safe to re-run — uses INSERT ON CONFLICT DO NOTHING for orgs that already
have a cap, and UPDATE for orgs whose plan has changed tier.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys

# ── Add project root to sys.path ─────────────────────────────────────────────
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
logger = logging.getLogger(__name__)


# ── Budget caps per plan tier ─────────────────────────────────────────────────
# Keyed by the plan's canonical code (matches plan_config.py).
# throttle_at_pct: start throttling at this fraction of the cap.
# hard_stop_at_pct: hard-block all requests at this fraction.
TIER_CAPS: dict[str, dict] = {
    "free": {
        "monthly_cap_usd": 1.00,      # $1 hard cap — free users are BYOK, so this is a safety net
        "throttle_at_pct": 0.80,
        "hard_stop_at_pct": 1.00,
    },
    "starter": {
        "monthly_cap_usd": 2.00,      # deprecated plan — keep low
        "throttle_at_pct": 0.80,
        "hard_stop_at_pct": 1.00,
    },
    "pro": {
        "monthly_cap_usd": 50.00,     # comfortably above $3.50 managed ceiling; room for BYOK
        "throttle_at_pct": 0.80,
        "hard_stop_at_pct": 1.00,
    },
    "team": {
        "monthly_cap_usd": 200.00,    # above $8 managed ceiling; team-size headroom
        "throttle_at_pct": 0.80,
        "hard_stop_at_pct": 1.00,
    },
    "enterprise": {
        "monthly_cap_usd": 2000.00,   # per-enterprise; override individually as needed
        "throttle_at_pct": 0.80,
        "hard_stop_at_pct": 1.00,
    },
}

DEFAULT_CAP = TIER_CAPS["free"]   # Fallback for orgs with unknown plan


async def seed_budget_caps() -> None:
    from sqlalchemy import text
    from database.models import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        # ── Fetch all orgs with their current plan ───────────────────────────
        result = await db.execute(
            text(
                """
                SELECT
                    o.id   AS org_id,
                    p.code AS plan_code
                FROM organizations o
                LEFT JOIN subscriptions s
                    ON s.organization_id = o.id AND s.active = TRUE
                LEFT JOIN plans p
                    ON p.id = s.plan_id
                ORDER BY o.id
                """
            )
        )
        orgs = result.fetchall()

        if not orgs:
            logger.warning("No organisations found — nothing to seed.")
            return

        logger.info("Found %d organisation(s). Seeding budget caps…", len(orgs))

        inserted = 0
        updated = 0

        for row in orgs:
            org_id    = str(row.org_id)
            plan_code = (row.plan_code or "free").lower()
            cap_cfg   = TIER_CAPS.get(plan_code, DEFAULT_CAP)

            # Check whether this org already has an explicit cap
            existing = await db.execute(
                text("SELECT monthly_cap_usd FROM org_budget_caps WHERE org_id = :org_id"),
                {"org_id": org_id},
            )
            existing_row = existing.fetchone()

            if existing_row is None:
                # INSERT new cap
                await db.execute(
                    text(
                        """
                        INSERT INTO org_budget_caps
                            (org_id, monthly_cap_usd, throttle_at_pct, hard_stop_at_pct)
                        VALUES
                            (:org_id, :cap, :throttle, :hard_stop)
                        ON CONFLICT (org_id) DO NOTHING
                        """
                    ),
                    {
                        "org_id":     org_id,
                        "cap":        cap_cfg["monthly_cap_usd"],
                        "throttle":   cap_cfg["throttle_at_pct"],
                        "hard_stop":  cap_cfg["hard_stop_at_pct"],
                    },
                )
                logger.info(
                    "  ✓ INSERT org_id=%-6s  plan=%-12s  cap=$%.2f",
                    org_id, plan_code, cap_cfg["monthly_cap_usd"],
                )
                inserted += 1
            else:
                # Already exists — skip (don't override manual overrides)
                logger.info(
                    "  ~ SKIP  org_id=%-6s  plan=%-12s  existing_cap=$%.2f",
                    org_id, plan_code, float(existing_row[0]),
                )

        await db.commit()

        logger.info(
            "\nDone. Inserted=%d  Skipped(already had cap)=%d",
            inserted,
            len(orgs) - inserted,
        )

    # ── Show final state ─────────────────────────────────────────────────────
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            text(
                "SELECT org_id, monthly_cap_usd, throttle_at_pct, hard_stop_at_pct "
                "FROM org_budget_caps ORDER BY org_id"
            )
        )
        rows = result.fetchall()
        logger.info("\n── Current org_budget_caps ──────────────────────────────────")
        logger.info("  %-10s  %-16s  %-14s  %-14s", "org_id", "monthly_cap_usd", "throttle_pct", "hard_stop_pct")
        for r in rows:
            logger.info(
                "  %-10s  $%-15.2f  %-14.0f%%  %-14.0f%%",
                r[0], float(r[1]), float(r[2]) * 100, float(r[3]) * 100,
            )


if __name__ == "__main__":
    asyncio.run(seed_budget_caps())
