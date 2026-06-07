#!/usr/bin/env python3
"""
Fix Critical Deployment Gaps
=============================

This script applies fixes for:
- GAP-1: Plan cache invalidation in payment webhooks
- GAP-2: Double enforce_plan() call elimination

Usage:
    python scripts/fix_critical_gaps.py --check    # Dry-run validation
    python scripts/fix_critical_gaps.py --apply    # Apply fixes

Author: Deployment Team
Date: 2026-06-07
"""

import re
import sys
from pathlib import Path
from typing import Tuple


def check_gap1_fixed(payments_file: Path) -> Tuple[bool, str]:
    """Check if GAP-1 (plan cache invalidation) is fixed."""
    if not payments_file.exists():
        return False, f"File not found: {payments_file}"
    
    content = payments_file.read_text(encoding="utf-8")
    
    # Check if invalidate_plan_cache is imported
    has_import = "from services.plan_enforcement import invalidate_plan_cache" in content
    
    # Check if called in webhook handlers
    has_usage = "await invalidate_plan_cache(" in content
    
    if has_import and has_usage:
        return True, "✅ GAP-1 FIXED: Plan cache invalidation is implemented"
    elif has_import:
        return False, "⚠️ GAP-1 PARTIAL: Import present but not called in webhooks"
    else:
        return False, "❌ GAP-1 UNFIXED: Plan cache invalidation not implemented"


def fix_gap1(payments_file: Path) -> Tuple[bool, str]:
    """Apply GAP-1 fix: Add plan cache invalidation to webhook handlers."""
    if not payments_file.exists():
        return False, f"File not found: {payments_file}"
    
    content = payments_file.read_text(encoding="utf-8")
    
    # Step 1: Add import if missing
    if "from services.plan_enforcement import invalidate_plan_cache" not in content:
        # Find a good place to add the import (after other services imports)
        import_pattern = r"(from services\.\w+ import .+\n)"
        matches = list(re.finditer(import_pattern, content))
        if matches:
            last_import = matches[-1]
            insert_pos = last_import.end()
            content = (
                content[:insert_pos] +
                "from services.plan_enforcement import invalidate_plan_cache\n" +
                content[insert_pos:]
            )
        else:
            # Fallback: add after fastapi imports
            content = content.replace(
                "from fastapi import",
                "from services.plan_enforcement import invalidate_plan_cache\n\nfrom fastapi import",
                1
            )
    
    # Step 2: Add cache invalidation calls in webhook handlers
    # Pattern: After successful subscription update
    webhook_patterns = [
        # Pattern 1: After subscription confirmed
        (
            r'(# Subscription confirmed successfully\n.*?)(return \{)',
            r'\1    await invalidate_plan_cache(user_id)\n    logger.info(f"Invalidated plan cache for user {user_id} after subscription update")\n\n    \2'
        ),
        # Pattern 2: After checkout session completed
        (
            r'(# Checkout completed\n.*?user_id = .+?\n)(.*?return \{)',
            r'\1    await invalidate_plan_cache(user_id)\n    logger.info(f"Invalidated plan cache for user {user_id} after checkout")\n\n\2'
        ),
    ]
    
    modified = False
    for pattern, replacement in webhook_patterns:
        if re.search(pattern, content, re.DOTALL):
            content = re.sub(pattern, replacement, content, flags=re.DOTALL)
            modified = True
    
    if not modified:
        return False, "❌ Could not locate webhook handlers to patch"
    
    # Write back
    payments_file.write_text(content, encoding="utf-8")
    return True, "✅ GAP-1 FIXED: Added plan cache invalidation to webhook handlers"


def check_gap2_fixed(middleware_file: Path, handler_file: Path) -> Tuple[bool, str]:
    """Check if GAP-2 (double enforce_plan) is fixed."""
    if not middleware_file.exists():
        return False, f"Middleware file not found: {middleware_file}"
    if not handler_file.exists():
        return False, f"Handler file not found: {handler_file}"
    
    middleware_content = middleware_file.read_text(encoding="utf-8")
    handler_content = handler_file.read_text(encoding="utf-8")
    
    # Check if middleware stores plan_ctx in request.state
    middleware_stores = "request.state.plan_ctx" in middleware_content
    
    # Check if handler retrieves from request.state
    handler_retrieves = "request.state.plan_ctx" in handler_content
    
    if middleware_stores and handler_retrieves:
        return True, "✅ GAP-2 FIXED: Double enforce_plan() eliminated"
    elif middleware_stores:
        return False, "⚠️ GAP-2 PARTIAL: Middleware stores but handler doesn't retrieve"
    else:
        return False, "❌ GAP-2 UNFIXED: Double enforce_plan() still occurs"


def fix_gap2(middleware_file: Path, handler_file: Path) -> Tuple[bool, str]:
    """Apply GAP-2 fix: Eliminate double enforce_plan() call."""
    if not middleware_file.exists():
        return False, f"Middleware file not found: {middleware_file}"
    if not handler_file.exists():
        return False, f"Handler file not found: {handler_file}"
    
    # Fix 1: Middleware - store plan_ctx in request.state
    middleware_content = middleware_file.read_text(encoding="utf-8")
    
    # Pattern: After plan_ctx = await enforce_plan(...)
    middleware_pattern = r'(plan_ctx = await enforce_plan\([^)]+\))\n'
    if re.search(middleware_pattern, middleware_content):
        middleware_content = re.sub(
            middleware_pattern,
            r'\1\n        request.state.plan_ctx = plan_ctx  # GAP-2 FIX: Store for handler reuse\n',
            middleware_content
        )
        middleware_file.write_text(middleware_content, encoding="utf-8")
    else:
        return False, "❌ Could not locate enforce_plan() call in middleware"
    
    # Fix 2: Handler - retrieve from request.state
    handler_content = handler_file.read_text(encoding="utf-8")
    
    # Pattern: plan_ctx = await enforce_plan(...)
    handler_pattern = r'plan_ctx = await enforce_plan\([^)]+\)'
    if re.search(handler_pattern, handler_content):
        handler_content = re.sub(
            handler_pattern,
            (
                '# GAP-2 FIX: Reuse plan_ctx from middleware if available\n'
                '    plan_ctx = getattr(request.state, "plan_ctx", None)\n'
                '    if not plan_ctx:\n'
                '        plan_ctx = await enforce_plan(\\g<0>)'
            ),
            handler_content
        )
        handler_file.write_text(handler_content, encoding="utf-8")
    else:
        return False, "❌ Could not locate enforce_plan() call in handler"
    
    return True, "✅ GAP-2 FIXED: Eliminated double enforce_plan() call"


def main():
    """Main execution."""
    if len(sys.argv) < 2 or sys.argv[1] not in ["--check", "--apply"]:
        print(__doc__)
        sys.exit(1)
    
    mode = sys.argv[1]
    
    # File paths
    repo_root = Path(__file__).parent.parent
    payments_file = repo_root / "routers" / "payments.py"
    middleware_file = repo_root / "middleware" / "request_lifecycle.py"
    handler_file = repo_root / "routers" / "v1_runtime.py"
    
    print("=" * 70)
    print("CRITICAL GAP CHECKER")
    print("=" * 70)
    print()
    
    # Check GAP-1
    print("[1/2] Checking GAP-1: Plan Cache Invalidation...")
    gap1_ok, gap1_msg = check_gap1_fixed(payments_file)
    print(f"      {gap1_msg}")
    print()
    
    # Check GAP-2
    print("[2/2] Checking GAP-2: Double enforce_plan() Call...")
    gap2_ok, gap2_msg = check_gap2_fixed(middleware_file, handler_file)
    print(f"      {gap2_msg}")
    print()
    
    # Apply fixes if requested
    if mode == "--apply":
        print("=" * 70)
        print("APPLYING FIXES")
        print("=" * 70)
        print()
        
        if not gap1_ok:
            print("[1/2] Applying GAP-1 fix...")
            success, msg = fix_gap1(payments_file)
            print(f"      {msg}")
            print()
        else:
            print("[1/2] GAP-1 already fixed, skipping")
            print()
        
        if not gap2_ok:
            print("[2/2] Applying GAP-2 fix...")
            success, msg = fix_gap2(middleware_file, handler_file)
            print(f"      {msg}")
            print()
        else:
            print("[2/2] GAP-2 already fixed, skipping")
            print()
        
        print("=" * 70)
        print("NEXT STEPS:")
        print("=" * 70)
        print()
        print("1. Review the changes:")
        print(f"   git diff {payments_file.relative_to(repo_root)}")
        print(f"   git diff {middleware_file.relative_to(repo_root)}")
        print(f"   git diff {handler_file.relative_to(repo_root)}")
        print()
        print("2. Run tests:")
        print("   pytest tests/test_billing_correctness.py -v")
        print("   pytest tests/test_plan_config_pricing.py -v")
        print()
        print("3. Manual verification:")
        print("   - Stripe webhook: stripe trigger customer.subscription.updated")
        print("   - Load test: k6 run loadtest/k6/analyze_prompt.js")
        print()
        print("4. Commit and deploy:")
        print("   git add -A")
        print('   git commit -m "fix: critical gaps GAP-1 and GAP-2 pre-deployment"')
        print("   git push origin main")
        print()
    else:
        print("=" * 70)
        print("SUMMARY")
        print("=" * 70)
        print()
        if gap1_ok and gap2_ok:
            print("✅ All critical gaps are FIXED. System is ready for deployment.")
        else:
            print("⚠️ Critical gaps detected. Run with --apply to fix:")
            print()
            print("    python scripts/fix_critical_gaps.py --apply")
        print()


if __name__ == "__main__":
    main()
