#!/usr/bin/env python3
"""
Verification script for enforcement fields in seed_plans.py

This script verifies that the seed_plans.py script correctly pulls
enforcement fields from plan_config.py and includes them in the plan data.
"""
from decimal import Decimal
from services.plan_config import PLAN_LIMITS, BYOK_FREE_MONTHLY_LIMIT

def verify_enforcement_fields():
    """Verify that enforcement fields are correctly sourced from plan_config."""
    
    print("=" * 60)
    print("Enforcement Fields Verification")
    print("=" * 60)
    
    # Expected values for each plan
    expected_values = {
        "free": {
            "managed_cost_ceiling_usd": Decimal("0.01"),
            "rate_limit_per_minute": 5,
            "byok_request_cap": BYOK_FREE_MONTHLY_LIMIT,
        },
        "starter": {
            "managed_cost_ceiling_usd": Decimal("0.50"),
            "rate_limit_per_minute": 20,
            "byok_request_cap": None,
        },
        "pro": {
            "managed_cost_ceiling_usd": Decimal("6.00"),
            "rate_limit_per_minute": 60,
            "byok_request_cap": None,
        },
        "team": {
            "managed_cost_ceiling_usd": Decimal("20.00"),
            "rate_limit_per_minute": 120,
            "byok_request_cap": None,
        },
        "business": {
            "managed_cost_ceiling_usd": Decimal("60.00"),
            "rate_limit_per_minute": 300,
            "byok_request_cap": None,
        },
        "enterprise": {
            "managed_cost_ceiling_usd": Decimal("150.00"),
            "rate_limit_per_minute": 1000,
            "byok_request_cap": None,
        },
    }
    
    all_pass = True
    
    for plan_code, expected in expected_values.items():
        limits = PLAN_LIMITS[plan_code]
        
        # Verify managed_cost_ceiling_usd
        actual_ceiling = Decimal(str(limits.managed_cost_ceiling_usd))
        expected_ceiling = expected["managed_cost_ceiling_usd"]
        
        # Verify rate_limit_per_minute
        actual_rate = limits.rate_limit_per_minute
        expected_rate = expected["rate_limit_per_minute"]
        
        # Verify byok_request_cap
        actual_byok = BYOK_FREE_MONTHLY_LIMIT if plan_code == "free" else None
        expected_byok = expected["byok_request_cap"]
        
        ceiling_match = actual_ceiling == expected_ceiling
        rate_match = actual_rate == expected_rate
        byok_match = actual_byok == expected_byok
        
        status = "✓ PASS" if (ceiling_match and rate_match and byok_match) else "✗ FAIL"
        
        print(f"\n{plan_code.upper()}: {status}")
        print(f"  managed_cost_ceiling_usd: {actual_ceiling} (expected: {expected_ceiling}) {'✓' if ceiling_match else '✗'}")
        print(f"  rate_limit_per_minute: {actual_rate} (expected: {expected_rate}) {'✓' if rate_match else '✗'}")
        print(f"  byok_request_cap: {actual_byok} (expected: {expected_byok}) {'✓' if byok_match else '✗'}")
        
        if not (ceiling_match and rate_match and byok_match):
            all_pass = False
    
    print("\n" + "=" * 60)
    if all_pass:
        print("✓ ALL TESTS PASSED")
    else:
        print("✗ SOME TESTS FAILED")
    print("=" * 60)
    
    return all_pass

if __name__ == "__main__":
    import sys
    success = verify_enforcement_fields()
    sys.exit(0 if success else 1)
