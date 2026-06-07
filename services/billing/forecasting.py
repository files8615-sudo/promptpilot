import logging
from datetime import datetime, timezone
from dateutil.relativedelta import relativedelta  # pip install python-dateutil
from decimal import Decimal
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

logger = logging.getLogger(__name__)


class SpendForecastService:
    """
    Generates monthly spend forecasts for an org.

    Current algorithm: weighted linear extrapolation using the last 6
    billing periods, with a conservative 5 % monthly growth assumption
    and ±10 % confidence band.

    Production upgrade path: replace with an ARIMA or Facebook Prophet
    model by swapping out ``_extrapolate()`` — the rest of the pipeline
    stays unchanged.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def generate_forecast(
        self,
        org_id: str,
        tenant_id: str,
        periods: int = 3,
    ) -> list[dict]:
        """
        Generate spend forecasts for the next ``periods`` calendar months.

        Args:
            org_id:    Organisation to forecast for.
            tenant_id: Owning tenant (stored in the forecast rows).
            periods:   How many future months to project (default 3).

        Returns:
            List of dicts with keys: period, predicted, confidence_low,
            confidence_high, will_exceed_cap, days_until_cap.
        """
        history = await self._fetch_history(org_id, lookback_months=6)

        if not history:
            logger.info(
                "SpendForecastService: no spend history for org=%s — "
                "skipping forecast",
                org_id,
            )
            return []

        avg_spend = sum(float(row[1]) for row in history) / len(history)
        cap_usd = await self._fetch_cap(org_id)

        forecasts: list[dict] = []
        # Use relativedelta to advance by exact calendar months so that
        # going past December never produces month > 12.
        base_date = datetime.now(timezone.utc)

        for i in range(1, periods + 1):
            target_date = base_date + relativedelta(months=i)
            forecast_period = target_date.strftime("%Y-%m")

            predicted = self._extrapolate(avg_spend, i)
            conf_low = round(predicted * 0.90, 4)
            conf_high = round(predicted * 1.10, 4)

            will_exceed_cap = bool(cap_usd and predicted > cap_usd)
            days_until_cap: int | None = None

            if cap_usd and avg_spend > 0 and not will_exceed_cap:
                # Rough linear estimate: how many extra days until spend hits cap
                daily_rate = avg_spend / 30.0
                if daily_rate > 0:
                    days_until_cap = max(0, int((cap_usd - avg_spend) / daily_rate))

            row_id = await self._upsert_forecast(
                org_id=org_id,
                tenant_id=tenant_id,
                forecast_period=forecast_period,
                predicted=predicted,
                conf_low=conf_low,
                conf_high=conf_high,
                will_exceed_cap=will_exceed_cap,
                days_until_cap=days_until_cap,
            )

            forecasts.append(
                {
                    "id": row_id,
                    "period": forecast_period,
                    "predicted": round(predicted, 4),
                    "confidence_low": conf_low,
                    "confidence_high": conf_high,
                    "will_exceed_cap": will_exceed_cap,
                    "days_until_cap": days_until_cap,
                }
            )

        await self.db.commit()
        logger.info(
            "SpendForecastService: generated %d forecast(s) for org=%s",
            len(forecasts), org_id,
        )
        return forecasts

    # ── Private helpers ────────────────────────────────────────────────────

    @staticmethod
    def _extrapolate(avg_spend: float, months_ahead: int) -> float:
        """
        Simple compound-growth extrapolation.
        Replace this with ARIMA / Prophet for ML-grade forecasting.
        """
        return avg_spend * (1.05 ** months_ahead)

    async def _fetch_history(
        self, org_id: str, lookback_months: int = 6
    ) -> list:
        """Fetch up to ``lookback_months`` historical spend rows."""
        query = text(
            """
            SELECT billing_period, spend_usd
            FROM org_spend_tracking
            WHERE org_id = :org_id
            ORDER BY billing_period DESC
            LIMIT :limit
            """
        )
        res = await self.db.execute(
            query, {"org_id": org_id, "limit": lookback_months}
        )
        return res.fetchall()

    async def _fetch_cap(self, org_id: str) -> float | None:
        """Fetch the org's monthly cap, or None if unconfigured."""
        try:
            res = await self.db.execute(
                text(
                    "SELECT monthly_cap_usd FROM org_budget_caps "
                    "WHERE org_id = :org_id LIMIT 1"
                ),
                {"org_id": org_id},
            )
            row = res.fetchone()
            return float(row[0]) if row and row[0] else None
        except Exception as exc:
            logger.warning(
                "SpendForecastService._fetch_cap: error for org=%s: %s",
                org_id, exc,
            )
            return None

    async def _upsert_forecast(
        self,
        org_id: str,
        tenant_id: str,
        forecast_period: str,
        predicted: float,
        conf_low: float,
        conf_high: float,
        will_exceed_cap: bool,
        days_until_cap: int | None,
    ) -> str:
        """
        Upsert a forecast row and return its UUID string.
        ON CONFLICT on (org_id, forecast_period) refreshes the prediction.
        """
        result = await self.db.execute(
            text(
                """
                INSERT INTO spend_forecasts
                    (id, org_id, tenant_id, forecast_period,
                     predicted_spend_usd, confidence_low, confidence_high,
                     will_exceed_cap, days_until_cap)
                VALUES
                    (gen_random_uuid(), :org_id, :tenant_id, :period,
                     :pred, :low, :high, :exceeds, :days)
                ON CONFLICT (org_id, forecast_period) DO UPDATE
                    SET predicted_spend_usd = EXCLUDED.predicted_spend_usd,
                        confidence_low      = EXCLUDED.confidence_low,
                        confidence_high     = EXCLUDED.confidence_high,
                        will_exceed_cap     = EXCLUDED.will_exceed_cap,
                        days_until_cap      = EXCLUDED.days_until_cap
                RETURNING id
                """
            ),
            {
                "org_id": org_id,
                "tenant_id": tenant_id,
                "period": forecast_period,
                "pred": predicted,
                "low": conf_low,
                "high": conf_high,
                "exceeds": will_exceed_cap,
                "days": days_until_cap,
            },
        )
        await self.db.flush()
        row_id = result.scalar_one_or_none()
        return str(row_id) if row_id else ""
