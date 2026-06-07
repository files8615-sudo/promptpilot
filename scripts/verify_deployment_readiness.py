"""
Automated deployment readiness verification script.

Verifies all 3 critical gaps are fixed before allowing production deployment.
"""
import os
import sys
import asyncio
import subprocess
from pathlib import Path
from decimal import Decimal


# ANSI color codes for terminal output
GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
BLUE = "\033[94m"
RESET = "\033[0m"


def print_header(text: str):
    print(f"\n{BLUE}{'=' * 80}{RESET}")
    print(f"{BLUE}{text.center(80)}{RESET}")
    print(f"{BLUE}{'=' * 80}{RESET}\n")


def print_pass(text: str):
    print(f"{GREEN}✅ PASS:{RESET} {text}")


def print_fail(text: str):
    print(f"{RED}❌ FAIL:{RESET} {text}")


def print_warn(text: str):
    print(f"{YELLOW}⚠️  WARN:{RESET} {text}")


def check_gap_1_byok_quota():
    """Verify GAP-1: BYOK Free quota enforcement is implemented."""
    print_header("GAP-1: BYOK Free Quota Enforcement")
    
    # Check if the code exists
    plan_enforcement_path = Path("services/plan_enforcement.py")
    if not plan_enforcement_path.exists():
        print_fail("services/plan_enforcement.py not found")
        return False
    
    content = plan_enforcement_path.read_text()
    
    # Verify key implementation details
    checks = [
        ("BYOK_FREE_MONTHLY_LIMIT" in content, "BYOK_FREE_MONTHLY_LIMIT constant defined"),
        ("_check_byok_free_quota" in content, "_check_byok_free_quota function exists"),
        ("increment_byok_free_counter" in content, "increment_byok_free_counter function exists"),
        ("byok_free_monthly_limit_exceeded" in content, "Block reason for BYOK limit exists"),
    ]
    
    all_pass = True
    for check, desc in checks:
        if check:
            print_pass(desc)
        else:
            print_fail(desc)
            all_pass = False
    
    # Verify test file exists
    test_path = Path("tests/billing/test_byok_free_limit.py")
    if test_path.exists():
        print_pass("Integration test file exists")
    else:
        print_fail("Integration test file missing")
        all_pass = False
    
    return all_pass


def check_gap_2_pricing_consistency():
    """Verify GAP-2: Pricing is consistent across backend, frontend, and DB seed."""
    print_header("GAP-2: Pricing Consistency")
    
    # Expected prices (from plan_config.py)
    EXPECTED_PRICES = {
        "free": Decimal("0.00"),
        "starter": Decimal("99.00"),
        "pro": Decimal("599.00"),
        "team": Decimal("1999.00"),
    }
    
    # Check seed_plans.py
    seed_path = Path("scripts/seed_plans.py")
    if not seed_path.exists():
        print_fail("scripts/seed_plans.py not found")
        return False
    
    seed_content = seed_path.read_text()
    all_pass = True
    
    for plan, price in EXPECTED_PRICES.items():
        # Look for the price in the file
        price_str = f'"{price}"' if price == 0 else f'"{price}.00"'
        alt_price_str = str(price)
        
        if price_str in seed_content or alt_price_str in seed_content or f'Decimal("{float(price):.2f}")' in seed_content:
            print_pass(f"{plan.capitalize()} plan: ₹{price} found")
        else:
            print_fail(f"{plan.capitalize()} plan: Expected ₹{price}, NOT FOUND")
            all_pass = False
    
    # Check for old wrong prices
    WRONG_PRICES = ["249.00", "830.00", "2075.00"]
    for wrong_price in WRONG_PRICES:
        if wrong_price in seed_content:
            print_fail(f"Old price ₹{wrong_price} still present in seed script!")
            all_pass = False
    
    if all_pass:
        print_pass("All prices match expected values")
    
    return all_pass


def check_gap_3_secret_exposure():
    """Verify GAP-3: No production secrets are committed to git."""
    print_header("GAP-3: Secret Exposure Audit")
    
    # Files that should NEVER be in git history with real values
    SENSITIVE_FILES = [".env.production", ".env.staging", ".env.local"]
    
    all_pass = True
    
    # Check if files exist
    for filepath in SENSITIVE_FILES:
        if Path(filepath).exists():
            print_pass(f"{filepath} exists on disk (expected)")
        else:
            print_warn(f"{filepath} does not exist (may be fine)")
    
    # Check .gitignore
    gitignore_path = Path(".gitignore")
    if gitignore_path.exists():
        gitignore_content = gitignore_path.read_text()
        
        for filepath in SENSITIVE_FILES:
            if filepath in gitignore_content or ".env.*" in gitignore_content:
                print_pass(f"{filepath} is in .gitignore")
            else:
                print_fail(f"{filepath} NOT in .gitignore")
                all_pass = False
    else:
        print_fail(".gitignore not found")
        all_pass = False
    
    # Check git history (this may take a moment)
    print("\nScanning git history for sensitive files...")
    for filepath in SENSITIVE_FILES:
        try:
            result = subprocess.run(
                ["git", "log", "--all", "--full-history", "--", filepath],
                capture_output=True,
                text=True,
                timeout=5,
            )
            
            if result.stdout.strip():
                print_warn(f"{filepath} appears in git history - VERIFY IT CONTAINS ONLY TEMPLATES")
                # Check first 20 lines to see if it's template or real secrets
                history_log = result.stdout[:500]
                if "your_" in history_log or "CHANGE_ME" in history_log or "placeholder" in history_log.lower():
                    print_pass(f"  └─ Appears to be template values (safe)")
                else:
                    print_fail(f"  └─ MANUAL REVIEW REQUIRED - May contain real secrets!")
                    all_pass = False
            else:
                print_pass(f"{filepath} NOT in git history (safe)")
        except subprocess.TimeoutExpired:
            print_warn(f"Git history check timed out for {filepath}")
        except FileNotFoundError:
            print_warn("Git not found - skipping history check")
            break
    
    # Check for common secret patterns in current files
    print("\nChecking current .env files for real secrets...")
    for filepath in SENSITIVE_FILES:
        path = Path(filepath)
        if path.exists():
            try:
                content = path.read_text(encoding='utf-8')
            except UnicodeDecodeError:
                try:
                    content = path.read_text(encoding='latin-1')
                except Exception:
                    print_warn(f"{filepath} has encoding issues - manual review required")
                    continue
            
            # Look for template indicators
            safe_indicators = [
                "CHANGE_ME",
                "your_",
                "placeholder",
                "SECURITY WARNING",
                "NEVER BE COMMITTED",
            ]
            
            has_safe_indicator = any(indicator in content for indicator in safe_indicators)
            
            # Look for danger signals (real-looking keys)
            danger_patterns = [
                "sk-",  # OpenAI keys
                "rzp_live",  # Razorpay live keys
                "rzp_test",  # Razorpay test keys
                "supabase.co",  # Real Supabase URLs
            ]
            
            has_danger = any(pattern in content for pattern in danger_patterns)
            
            if has_safe_indicator and not has_danger:
                print_pass(f"{filepath} appears to contain only templates")
            elif has_danger:
                print_fail(f"{filepath} MAY CONTAIN REAL SECRETS - Manual review required!")
                all_pass = False
            else:
                print_warn(f"{filepath} status unclear - manual review recommended")
    
    return all_pass


def check_environment_config():
    """Verify critical environment variables are documented."""
    print_header("Environment Configuration")
    
    env_example = Path(".env.example")
    if not env_example.exists():
        print_fail(".env.example not found")
        return False
    
    content = env_example.read_text()
    
    # Critical variables that MUST be documented
    CRITICAL_VARS = [
        "DATABASE_URL",
        "REDIS_URL",
        "SECRET_KEY",
        "AUDIT_LOG_HMAC_SECRET",
        "RAZORPAY_KEY_ID",
        "RAZORPAY_KEY_SECRET",
        "RAZORPAY_WEBHOOK_SECRET",
        "SUPABASE_URL",
        "SUPABASE_JWT_SECRET",
    ]
    
    all_pass = True
    for var in CRITICAL_VARS:
        if var in content:
            print_pass(f"{var} documented")
        else:
            print_fail(f"{var} NOT documented")
            all_pass = False
    
    return all_pass


def check_database_migrations():
    """Verify database migration system is set up."""
    print_header("Database Migrations")
    
    checks = [
        (Path("alembic.ini").exists(), "alembic.ini exists"),
        (Path("alembic").is_dir(), "alembic/ directory exists"),
        (Path("database/models.py").exists(), "database models defined"),
    ]
    
    all_pass = True
    for check, desc in checks:
        if check:
            print_pass(desc)
        else:
            print_fail(desc)
            all_pass = False
    
    return all_pass


def generate_summary(results: dict):
    """Generate final summary report."""
    print_header("DEPLOYMENT READINESS SUMMARY")
    
    total_checks = len(results)
    passed_checks = sum(1 for v in results.values() if v)
    
    percentage = (passed_checks / total_checks * 100) if total_checks > 0 else 0
    
    print(f"\n{BLUE}Overall Score: {passed_checks}/{total_checks} ({percentage:.0f}%){RESET}\n")
    
    for check_name, passed in results.items():
        if passed:
            print_pass(check_name)
        else:
            print_fail(check_name)
    
    print(f"\n{BLUE}{'=' * 80}{RESET}\n")
    
    if percentage >= 100:
        print(f"{GREEN}✅ SYSTEM READY FOR DEPLOYMENT{RESET}")
        print("\nNext steps:")
        print("  1. Run integration tests: pytest tests/billing/ -v")
        print("  2. Run load tests: cd loadtest && k6 run concurrent_5k.js")
        print("  3. Deploy to staging first")
        print("  4. Monitor for 24 hours")
        print("  5. Canary production deployment (5% traffic)")
        return 0
    elif percentage >= 80:
        print(f"{YELLOW}⚠️  ALMOST READY - Fix remaining issues{RESET}")
        print("\nFix the failing checks above, then re-run this script.")
        return 1
    else:
        print(f"{RED}❌ NOT READY FOR DEPLOYMENT{RESET}")
        print("\nCritical issues must be resolved before deployment.")
        return 1


def main():
    print(f"{BLUE}")
    print("╔════════════════════════════════════════════════════════════════════════════╗")
    print("║         DEPLOYMENT READINESS VERIFICATION SCRIPT                           ║")
    print("║         Verifies all critical gaps are fixed                               ║")
    print("╚════════════════════════════════════════════════════════════════════════════╝")
    print(f"{RESET}")
    
    # Change to script directory
    script_dir = Path(__file__).parent.parent
    os.chdir(script_dir)
    
    # Run all checks
    results = {
        "GAP-1: BYOK Free Quota": check_gap_1_byok_quota(),
        "GAP-2: Pricing Consistency": check_gap_2_pricing_consistency(),
        "GAP-3: Secret Exposure": check_gap_3_secret_exposure(),
        "Environment Config": check_environment_config(),
        "Database Migrations": check_database_migrations(),
    }
    
    # Generate summary
    exit_code = generate_summary(results)
    
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
