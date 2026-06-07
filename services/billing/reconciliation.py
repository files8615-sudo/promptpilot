import logging
from decimal import Decimal
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

logger = logging.getLogger(__name__)

# A provider invoice is considered reconciled when the delta between our
# internal ledger and the provider's invoice is within this percentage.
_RECONCILE_TOLERANCE_PCT = 0.02   # 2 %


class ProviderReconciliationService:
    """
    Compares the platform's internal LLM cost ledger against a provider's
    external invoice for a given billing period.

    The result is written to ``provider_reconciliations`` as an idempotent
    upsert — re-running for the same (provider_id, billing_period) pair
    simply refreshes the row with the latest figures.

    Status values:
        "reconciled"  — delta is within the 2 % tolerance.
        "disputed"    — delta exceeds the 2 % tolerance; human review needed.
        "zero_invoice" — the provider invoice amount is zero (skipped).
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def reconcile(
        self,
        provider_id: str,
        billing_period: str,
        provider_invoice_usd: float,
    ) -> dict:
        """
        Compare the platform's accumulated cost for ``provider_id`` during
        ``billing_period`` against the provider's own invoice figure.

        Args:
            provider_id:          e.g. "openai", "anthropic", "groq"
            billing_period:       e.g. "2026-05"
            provider_invoice_usd: The dollar amount on the provider's invoice.

        Returns:
            dict with keys: status, provider_id, billing_period,
                            platform_cost_usd, provider_invoice_usd,
                            delta_usd, delta_pct
        """
        if provider_invoice_usd <= 0:
            logger.warning(
                "ProviderReconciliation: zero invoice for provider=%s period=%s — skipping",
                provider_id, billing_period,
            )
            return {
                "status": "zero_invoice",
                "provider_id": provider_id,
                "billing_period": billing_period,
            }

        # ── Sum internal LLM spend from routing_outcomes_dataset ─────────────
        # routing_outcomes_dataset is the canonical per-request cost table
        # (created in migration 0022).  provider_id is stored as a string
        # matching the keys used throughout the platform ("openai", etc.).
        query = text(
            """
            SELECT COALESCE(SUM(cost_usd), 0.0)
            FROM routing_outcomes_dataset
            WHERE provider_id    = :provider_id
              AND TO_CHAR(routed_at, 'YYYY-MM') = :period
            """
        )
        res = await self.db.execute(
            query, {"provider_id": provider_id, "period": billing_period}
        )
        platform_cost = float(res.scalar() or 0.0)

        delta = platform_cost - provider_invoice_usd
        delta_pct = delta / provider_invoice_usd  # provider_invoice_usd > 0 guaranteed above

        status = "reconciled" if abs(delta_pct) < _RECONCILE_TOLERANCE_PCT else "disputed"

        if status == "disputed":
            logger.warning(
                "ProviderReconciliation DISPUTED: provider=%s period=%s "
                "platform_cost=%.4f provider_invoice=%.4f delta=%.4f (%.2f%%)",
                provider_id, billing_period,
                platform_cost, provider_invoice_usd,
                delta, delta_pct * 100,
            )

        # ── Upsert into provider_reconciliations ──────────────────────────
        insert_q = text(
            """
            INSERT INTO provider_reconciliations
                (provider_id, billing_period,
                 platform_cost_usd, provider_cost_usd,
                 delta_usd, status)
            VALUES
                (:provider_id, :period,
                 :platform, :invoice,
                 :delta, :status)
            ON CONFLICT (provider_id, billing_period) DO UPDATE
                SET platform_cost_usd = EXCLUDED.platform_cost_usd,
                    provider_cost_usd = EXCLUDED.provider_cost_usd,
                    delta_usd         = EXCLUDED.delta_usd,
                    status            = EXCLUDED.status
            """
        )
        await self.db.execute(
            insert_q,
            {
                "provider_id": provider_id,
                "period": billing_period,
                "platform": platform_cost,
                "invoice": provider_invoice_usd,
                "delta": delta,
                "status": status,
            },
        )
        await self.db.commit()

        result = {
            "status": status,
            "provider_id": provider_id,
            "billing_period": billing_period,
            "platform_cost_usd": round(platform_cost, 6),
            "provider_invoice_usd": round(provider_invoice_usd, 6),
            "delta_usd": round(delta, 6),
            "delta_pct": round(delta_pct * 100, 4),
        }
        logger.info("ProviderReconciliation: %s", result)
        return result
