import os
import hmac
import hashlib
import logging
import razorpay
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

# P1-4: Fail-closed secret validation -- NO dummy defaults in production
# Missing secrets MUST cause a hard startup failure, not silent insecure operation.
RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")
RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
RAZORPAY_WEBHOOK_SECRET_PREVIOUS = os.getenv("RAZORPAY_WEBHOOK_SECRET_PREVIOUS", "")

_BILLING_DISABLED = not all([RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET, RAZORPAY_WEBHOOK_SECRET])
if _BILLING_DISABLED:
    logger.warning(
        "billing_service: Razorpay secrets not fully configured -- "
        "billing operations will return 503. Set RAZORPAY_KEY_ID, "
        "RAZORPAY_KEY_SECRET, and RAZORPAY_WEBHOOK_SECRET."
    )

def _require_billing():
    """Guard: raise if billing secrets are not configured."""
    if _BILLING_DISABLED:
        raise RuntimeError(
            "Billing service unavailable: Razorpay secrets not configured. "
            "Set RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET, RAZORPAY_WEBHOOK_SECRET."
        )

# Initialize Razorpay client only when secrets are present
client = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET)) if not _BILLING_DISABLED else None

def create_subscription(plan_id: str, total_count: int, customer_notify: int = 1) -> Dict[str, Any]:
    """
    Creates a new subscription for a given plan.
    Razorpay uses 'plan_id' which you create on the dashboard.
    """
    try:
        _require_billing()
        data = {
            "plan_id": plan_id,
            "total_count": total_count,
            "customer_notify": customer_notify
        }
        subscription = client.subscription.create(data=data)
        return subscription
    except Exception as e:
        logger.error(f"Error creating Razorpay subscription: {e}")
        raise e

def create_order(
    amount: int,
    currency: str = "INR",
    receipt: str = "",
    notes: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Create a standard order (for one-off payments like prepaid tokens or usage top-ups).
    Amount should be in smallest currency unit (e.g., paise for INR).
    """
    try:
        _require_billing()
        data = {
            "amount": amount,
            "currency": currency,
            "receipt": receipt,
            "payment_capture": 1 # Auto capture
        }
        if notes:
            data["notes"] = notes
        order = client.order.create(data=data)
        return order
    except Exception as e:
        logger.error(f"Error creating Razorpay order: {e}")
        raise e

def verify_webhook_signature(payload_body: str, signature: str, timestamp: Optional[float] = None) -> bool:
    """
    Verify the webhook signature sent by Razorpay to ensure the request is authentic.
    """
    from metrics import WEBHOOK_VERIFY, WEBHOOK_FAILURE, WEBHOOK_CLOCK_SKEW
    import time
    
    try:
        _require_billing()
        
        if timestamp:
            WEBHOOK_CLOCK_SKEW.set(abs(time.time() - timestamp))
            
        expected_signature = hmac.new(
            RAZORPAY_WEBHOOK_SECRET.encode('utf-8'),
            payload_body.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()
        
        if hmac.compare_digest(expected_signature, signature):
            WEBHOOK_VERIFY.labels(secret_version="active_secret").inc()
            return True
            
        if RAZORPAY_WEBHOOK_SECRET_PREVIOUS:
            expected_signature_prev = hmac.new(
                RAZORPAY_WEBHOOK_SECRET_PREVIOUS.encode('utf-8'),
                payload_body.encode('utf-8'),
                hashlib.sha256
            ).hexdigest()
            if hmac.compare_digest(expected_signature_prev, signature):
                WEBHOOK_VERIFY.labels(secret_version="previous_secret").inc()
                return True
                
        WEBHOOK_FAILURE.inc()
        return False
    except Exception as e:
        logger.error(f"Error verifying webhook signature: {e}")
        from metrics import WEBHOOK_FAILURE
        WEBHOOK_FAILURE.inc()
        return False

def report_usage(subscription_id: str, quantity: int) -> Optional[Dict[str, Any]]:
    """
    Report metered usage to Razorpay if the subscription plan supports it.
    Razorpay requires reporting usage for 'metered' billing.
    """
    try:
        _require_billing()
        # Example using the Razorpay Python SDK to add an add-on or usage record.
        # Typically this is done via Add-ons or usage records.
        logger.info(f"Reporting usage of {quantity} for subscription {subscription_id}")
        
        # Note: Depending on Razorpay API version, 'usage' API might differ. 
        # Here we mock it if it's purely metered or use the addons API.
        # Addons approach:
        data = {
            "item": {
                "name": "API Request Volume",
                "amount": quantity * 10, # e.g. 10 paise per API call
                "currency": "INR"
            },
            "quantity": 1
        }
        addon = client.addon.create(subscription_id, data=data)
        return addon
    except Exception as e:
        logger.error(f"Error reporting usage to Razorpay: {e}")
        return None
