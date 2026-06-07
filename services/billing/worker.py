import logging
import asyncio
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from services.billing.enforcement import BillingEnforcement
from services.billing.forecasting import SpendForecastService
from services.billing.reconciliation import ProviderReconciliationService

logger = logging.getLogger(__name__)

class BillingWorker:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.enforcer = BillingEnforcement(db)
        self.forecaster = SpendForecastService(db)
        self.reconciler = ProviderReconciliationService(db)

    async def run_billing_cycle(self):
        """
        Background job to run periodic billing tasks.
        In a real app, this would be an arq worker function or celery task.
        """
        logger.info("Starting billing cycle worker...")

        # 1. Enforce budgets for all orgs that have had recent activity
        query = text(
            "SELECT DISTINCT org_id FROM org_spend_tracking "
            "WHERE billing_period = to_char(NOW(), 'YYYY-MM')"
        )
        res = await self.db.execute(query)
        # SQLAlchemy async: fetchall() on a CursorResult is synchronous.
        # The result object itself is already resolved after the awaited execute().
        rows = res.fetchall()
        org_ids = [row[0] for row in rows]
        
        for org_id in org_ids:
            try:
                # check_and_alert updates limits and sends websocket events
                await self.enforcer.check_and_alert(str(org_id))
            except Exception as e:
                logger.error(f"Failed to check budget for org {org_id}: {e}")
                
            try:
                # generate updated forecast
                # Hardcoded tenant_id for simulation
                await self.forecaster.generate_forecast(str(org_id), tenant_id="tenant_default", periods=3)
            except Exception as e:
                logger.error(f"Failed to generate forecast for org {org_id}: {e}")
                
        # 2. Reconcile provider costs daily
        # Mock providers
        providers = ["openai", "anthropic", "cohere"]
        for provider in providers:
            try:
                period = datetime.now().strftime("%Y-%m")
                # This would normally pull from a vendor API
                mock_invoice_amount = 500.00 
                await self.reconciler.reconcile(provider, period, mock_invoice_amount)
            except Exception as e:
                logger.error(f"Failed to reconcile provider {provider}: {e}")
                
        logger.info("Billing cycle complete.")
