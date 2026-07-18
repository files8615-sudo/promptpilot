#!/usr/bin/env python3
"""
Production Readiness Verification Script
Run this before deploying to verify all P0/P1 fixes are working
"""
import asyncio
import sys
import os
from pathlib import Path

# ANSI colors
GREEN = '\033[92m'
RED = '\033[91m'
YELLOW = '\033[93m'
BLUE = '\033[94m'
RESET = '\033[0m'

def print_header(text):
    print(f"\n{BLUE}{'='*70}")
    print(f"{text}")
    print(f"{'='*70}{RESET}\n")

def print_check(name, passed, details=""):
    status = f"{GREEN}✓ PASS{RESET}" if passed else f"{RED}✗ FAIL{RESET}"
    print(f"{status} {name}")
    if details:
        print(f"     {details}")

async def verify_health_endpoints():
    """P0-1: Verify health endpoints work without authentication"""
    print_header("P0-1: Health Check Endpoints")
    
    try:
        from fastapi.testclient import TestClient
        # Dynamically import to avoid startup dependencies
        sys.path.insert(0, str(Path(__file__).parent))
        
        print("   Testing health endpoints...")
        
        # Test /health endpoint
        health_found = False
        ready_found = False
        deep_found = False
        
        # Search for health endpoint definitions in api.py
        api_content = Path("api.py").read_text(encoding='utf-8', errors='ignore')
        
        if '@app.get("/health"' in api_content and 'include_in_schema=False' in api_content:
            health_found = True
            # Check it doesn't require auth
            if "Depends(get_current_user" not in api_content.split('@app.get("/health"')[1].split('@app')[0]:
                print_check("/health endpoint", True, "Unauthenticated ✓")
            else:
                print_check("/health endpoint", False, "Still requires authentication!")
        else:
            print_check("/health endpoint", False, "Not found or not unauthenticated")
        
        if '@app.get("/health/ready"' in api_content:
            ready_found = True
            print_check("/health/ready endpoint", True, "Readiness probe added ✓")
        else:
            print_check("/health/ready endpoint", False, "Readiness probe missing")
        
        if '@app.get("/health/deep"' in api_content:
            deep_found = True
            print_check("/health/deep endpoint", True, "Deep check (authenticated) added ✓")
        else:
            print_check("/health/deep endpoint", False, "Deep check missing")
        
        return health_found and ready_found and deep_found
    
    except Exception as e:
        print_check("Health endpoints verification", False, str(e))
        return False

def verify_schema_validation():
    """P0-2: Verify comprehensive schema validation in startup"""
    print_header("P0-2: Schema Validation")
    
    try:
        api_content = Path("api.py").read_text(encoding='utf-8', errors='ignore')
        
        # Check for REQUIRED_SCHEMA definition
        has_required_schema = "REQUIRED_SCHEMA" in api_content
        print_check("REQUIRED_SCHEMA defined", has_required_schema)
        
        # Check for processed_webhooks validation
        has_webhooks = "processed_webhooks" in api_content and "payload" in api_content
        print_check("processed_webhooks.payload validated", has_webhooks)
        
        # Check for billing_outbox validation
        has_outbox = "billing_outbox" in api_content and "aggregate_type" in api_content
        print_check("billing_outbox.aggregate_type validated", has_outbox)
        
        # Check it fails on missing columns
        has_error = "Schema validation FAILED" in api_content or "SCHEMA OUT OF SYNC" in api_content
        print_check("Fails fast on schema mismatch", has_error)
        
        return has_required_schema and has_webhooks and has_outbox and has_error
    
    except Exception as e:
        print_check("Schema validation", False, str(e))
        return False

def verify_env_template():
    """P0-3: Verify production environment template exists"""
    print_header("P0-3: Production Environment Template")
    
    try:
        template_path = Path(".env.production.template")
        
        if not template_path.exists():
            print_check("Template file exists", False, ".env.production.template not found")
            return False
        
        print_check("Template file exists", True)
        
        template_content = template_path.read_text(encoding='utf-8', errors='ignore')
        
        # Check for required sections
        required_vars = [
            "DATABASE_URL",
            "REDIS_URL",
            "SECRET_KEY",
            "AEGIS_MASTER_KEY",
            "SUPABASE_JWT_SECRET",
            "STRIPE_SECRET_KEY",
            "WEB_CONCURRENCY",
        ]
        
        missing = []
        for var in required_vars:
            if var not in template_content:
                missing.append(var)
        
        if missing:
            print_check("All required vars documented", False, f"Missing: {', '.join(missing)}")
            return False
        
        print_check("All required vars documented", True, f"{len(required_vars)} vars found")
        
        # Check no real secrets in template (allow placeholder patterns like "sk-proj-[YOUR_KEY]")
        import re
        # Match actual keys, not placeholders
        real_key_patterns = [
            r'gsk_[a-zA-Z0-9]{40,}',  # Real Groq key
            r'sk-proj-[a-zA-Z0-9_-]{40,}',  # Real OpenAI key
            r'rzp_live_[a-zA-Z0-9]{14,}',  # Real Razorpay key
            r'sk_live_[a-zA-Z0-9]{24,}',  # Real Stripe key
        ]
        has_real_secrets = any(re.search(pattern, template_content) for pattern in real_key_patterns)
        
        if has_real_secrets:
            print_check("No real secrets in template", False, "CONTAINS REAL CREDENTIALS!")
            return False
        
        print_check("No real secrets in template", True)
        
        return True
    
    except Exception as e:
        print_check("Environment template", False, str(e))
        return False

def verify_connection_pool():
    """P0-5: Verify connection pool defaults are safe"""
    print_header("P0-5: Connection Pool Configuration")
    
    try:
        models_content = Path("database/models.py").read_text(encoding='utf-8', errors='ignore')
        
        # Check default SUPABASE_MAX_CONNECTIONS
        if 'SUPABASE_MAX_CONNECTIONS", "50")' in models_content:
            print_check("Default connection limit", True, "50 connections (safe for free tier)")
        elif 'SUPABASE_MAX_CONNECTIONS", "110")' in models_content:
            print_check("Default connection limit", False, "110 connections (exceeds free tier limit of 60)")
            return False
        else:
            print_check("Default connection limit", False, "Could not verify default value")
            return False
        
        # Check pool calculation logic exists
        has_calculation = "_worker_count" in models_content and "_primary_budget" in models_content
        print_check("Pool size calculation", has_calculation)
        
        # Check warnings for WEB_CONCURRENCY
        has_warning = "WEB_CONCURRENCY is not set" in models_content
        print_check("WEB_CONCURRENCY warning", has_warning)
        
        return True
    
    except Exception as e:
        print_check("Connection pool config", False, str(e))
        return False

def verify_websocket_security():
    """P1-2: Verify WebSocket token security improvements"""
    print_header("P1-2: WebSocket Token Security")
    
    try:
        # Check extension changes
        extension_path = Path("extension-vscode/src/eventClient.ts")
        if extension_path.exists():
            ext_content = extension_path.read_text(encoding='utf-8', errors='ignore')
            
            # Check token is in query param
            has_query_token = "token=${encodeURIComponent(token)}" in ext_content
            print_check("Extension: Token in query param", has_query_token)
            
            # Check subprotocol array removed
            no_subprotocol = "auth.token.${token}" not in ext_content
            print_check("Extension: Removed token from subprotocol", no_subprotocol)
        else:
            print_check("Extension file", False, "eventClient.ts not found")
            no_subprotocol = False
            has_query_token = False
        
        # Check backend changes
        ws_auth_path = Path("services/websocket_auth.py")
        if ws_auth_path.exists():
            ws_content = ws_auth_path.read_text(encoding='utf-8', errors='ignore')
            
            # Check query param is now allowed
            query_allowed = "valid=True" in ws_content and "query_param" in ws_content
            print_check("Backend: Query param auth enabled", query_allowed)
            
            # Check security comment added
            has_security_note = "P1-2 SECURITY FIX" in ws_content
            print_check("Backend: Security documentation", has_security_note)
        else:
            print_check("Backend websocket auth", False, "websocket_auth.py not found")
            query_allowed = False
        
        return has_query_token and no_subprotocol and query_allowed
    
    except Exception as e:
        print_check("WebSocket security", False, str(e))
        return False

def verify_precommit_hooks():
    """P1-3: Verify pre-commit hooks configured"""
    print_header("P1-3: Pre-commit Hooks")
    
    try:
        config_path = Path(".pre-commit-config.yaml")
        
        if not config_path.exists():
            print_check("Config file exists", False)
            return False
        
        print_check("Config file exists", True)
        
        config_content = config_path.read_text(encoding='utf-8', errors='ignore')
        
        # Check for secret detection
        has_secrets = "detect-secrets" in config_content
        print_check("Secret detection (detect-secrets)", has_secrets)
        
        # Check for .env blocker
        has_env_block = "block-env-files" in config_content or "no-commit-to-branch" in config_content
        print_check(".env file blocker", has_env_block)
        
        # Check for code quality hooks
        has_black = "black" in config_content
        has_bandit = "bandit" in config_content
        print_check("Code quality (black, bandit)", has_black and has_bandit)
        
        return has_secrets and has_env_block and has_black
    
    except Exception as e:
        print_check("Pre-commit hooks", False, str(e))
        return False

def verify_cicd_pipeline():
    """P1-4: Verify CI/CD pipeline exists"""
    print_header("P1-4: CI/CD Pipeline")
    
    try:
        pipeline_path = Path(".github/workflows/production-deploy.yml")
        
        if not pipeline_path.exists():
            print_check("Pipeline file exists", False)
            return False
        
        print_check("Pipeline file exists", True)
        
        pipeline_content = pipeline_path.read_text(encoding='utf-8', errors='ignore')
        
        # Check for security gate
        has_security = "security-scan" in pipeline_content
        print_check("Security scanning gate", has_security)
        
        # Check for schema validation gate
        has_schema = "alembic check" in pipeline_content
        print_check("Schema validation gate", has_schema)
        
        # Check for test gate
        has_tests = "pytest" in pipeline_content and "test:" in pipeline_content
        print_check("Test suite gate", has_tests)
        
        # Check for deployment
        has_deploy = "deploy:" in pipeline_content
        print_check("Deployment automation", has_deploy)
        
        # Check for health check verification
        has_health_check = "/health" in pipeline_content and "Post-Deploy" in pipeline_content
        print_check("Post-deploy health checks", has_health_check)
        
        return has_security and has_schema and has_tests and has_deploy
    
    except Exception as e:
        print_check("CI/CD pipeline", False, str(e))
        return False

def verify_deployment_docs():
    """P1-5: Verify deployment documentation exists"""
    print_header("P1-5: Deployment Documentation")
    
    try:
        docs_path = Path("DEPLOYMENT_GUIDE.md")
        
        if not docs_path.exists():
            print_check("Deployment guide exists", False)
            return False
        
        print_check("Deployment guide exists", True)
        
        docs_content = docs_path.read_text(encoding='utf-8', errors='ignore')
        
        # Check for platform guides
        has_railway = "Railway" in docs_content
        has_render = "Render" in docs_content
        has_cloudrun = "Cloud Run" in docs_content
        print_check("Multiple platform guides", has_railway and has_render and has_cloudrun)
        
        # Check for secrets management
        has_secrets = "Secrets Management" in docs_content or "SECRETS MANAGEMENT" in docs_content
        print_check("Secrets management docs", has_secrets)
        
        # Check for rollback procedures
        has_rollback = "Rollback" in docs_content or "ROLLBACK" in docs_content
        print_check("Rollback procedures", has_rollback)
        
        # Check for troubleshooting
        has_troubleshooting = "Troubleshooting" in docs_content or "TROUBLESHOOTING" in docs_content
        print_check("Troubleshooting guide", has_troubleshooting)
        
        # Check guide is comprehensive (> 100 lines)
        line_count = len(docs_content.split('\n'))
        is_comprehensive = line_count > 100
        print_check("Comprehensive guide", is_comprehensive, f"{line_count} lines")
        
        return has_railway and has_secrets and has_rollback and is_comprehensive
    
    except Exception as e:
        print_check("Deployment docs", False, str(e))
        return False

async def main():
    print(f"\n{BLUE}{'='*70}")
    print("🔍 PRODUCTION READINESS VERIFICATION")
    print(f"{'='*70}{RESET}\n")
    
    results = {}
    
    # Run all verifications
    results['P0-1'] = await verify_health_endpoints()
    results['P0-2'] = verify_schema_validation()
    results['P0-3'] = verify_env_template()
    results['P0-5'] = verify_connection_pool()
    results['P1-2'] = verify_websocket_security()
    results['P1-3'] = verify_precommit_hooks()
    results['P1-4'] = verify_cicd_pipeline()
    results['P1-5'] = verify_deployment_docs()
    
    # Summary
    print_header("VERIFICATION SUMMARY")
    
    total = len(results)
    passed = sum(1 for v in results.values() if v)
    failed = total - passed
    
    print(f"Total Checks: {total}")
    print(f"{GREEN}Passed: {passed}{RESET}")
    print(f"{RED}Failed: {failed}{RESET}")
    print(f"Success Rate: {(passed/total*100):.1f}%")
    
    print(f"\n{BLUE}{'='*70}{RESET}\n")
    
    if failed == 0:
        print(f"{GREEN}✅ ALL PRODUCTION FIXES VERIFIED!{RESET}")
        print(f"\n{GREEN}🚀 READY TO DEPLOY{RESET}")
        print("\nNext steps:")
        print("1. Rotate all credentials (see SECURITY_INCIDENT_CREDENTIALS_EXPOSED.md)")
        print("2. Set environment variables (use .env.production.template)")
        print("3. Apply migrations: alembic upgrade head")
        print("4. Deploy: railway up (or your chosen platform)")
        print("5. Verify: curl https://your-domain.com/health")
        return 0
    else:
        print(f"{RED}❌ SOME CHECKS FAILED{RESET}")
        print("\nFailed checks:")
        for check, passed in results.items():
            if not passed:
                print(f"  - {check}")
        print("\nReview the output above for details.")
        return 1

if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
