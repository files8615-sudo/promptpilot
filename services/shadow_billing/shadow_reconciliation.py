import json
from decimal import Decimal

class ShadowLedgerEngine:
    """
    Dual-path financial verification.
    Recalculates ledger from raw usage events and compares with the production ledger.
    """
    def __init__(self, db_pool, shadow_db_pool):
        self.db = db_pool
        self.shadow_db = shadow_db_pool

    async def process_shadow_billing(self, org_id: str, time_range: tuple):
        """
        Reconstructs the org's wallet balance entirely from raw inference events.
        """
        # 1. Fetch raw events
        raw_events = await self.db.fetch("SELECT tokens_used, cache_hit FROM usage_events WHERE org_id = $1", org_id)
        
        # 2. Re-calculate cost using independent logic
        shadow_cost = Decimal('0.00')
        for event in raw_events:
            rate = Decimal('0.0001') if not event['cache_hit'] else Decimal('0.00001')
            shadow_cost += Decimal(event['tokens_used']) * rate

        # 3. Fetch production computed ledger
        prod_invoices = await self.db.fetch("SELECT total_deducted FROM invoices WHERE org_id = $1", org_id)
        prod_cost = sum([i['total_deducted'] for i in prod_invoices])

        # 4. Compare and Alert
        if shadow_cost != prod_cost:
            delta = abs(shadow_cost - prod_cost)
            self._trigger_anomaly_alert(org_id, prod_cost, shadow_cost, delta)
            return False
            
        print(f"✅ [ORG {org_id}] Shadow Ledger exactly matches Production Ledger.")
        return True

    def _trigger_anomaly_alert(self, org_id: str, prod: Decimal, shadow: Decimal, delta: Decimal):
        alert_payload = {
            "severity": "CRITICAL",
            "type": "shadow_billing_mismatch",
            "org_id": org_id,
            "prod_ledger": str(prod),
            "shadow_ledger": str(shadow),
            "delta": str(delta)
        }
        print(f"🚨 SHADOW BILLING MISMATCH: {json.dumps(alert_payload)}")
        # Dispatch to PagerDuty/SIEM
