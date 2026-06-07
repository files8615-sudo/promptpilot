import logging
from services.ws_publisher import get_publisher

logger = logging.getLogger(__name__)

class BillingSpendPublisher:
    """
    Publisher specifically dedicated to billing updates, wrapping the core InsightsEventPublisher.
    """
    def __init__(self):
        self.publisher = get_publisher()

    async def publish_spend_update(self, org_id: str, current_spend: float, cap: float, utilization_pct: float):
        await self.publisher.publish_spend_update(org_id, current_spend, cap, utilization_pct)

    async def publish_budget_alert(self, org_id: str, threshold_pct: float, current_spend: float, cap: float):
        await self.publisher.publish_budget_alert(org_id, threshold_pct, current_spend, cap)

_billing_publisher = BillingSpendPublisher()

def get_billing_publisher() -> BillingSpendPublisher:
    return _billing_publisher
