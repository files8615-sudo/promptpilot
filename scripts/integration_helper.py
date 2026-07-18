#!/usr/bin/env python3
"""
Integration Helper Script

This script provides utilities to help with the security hardening integration:
- Test encryption setup
- Verify SSRF protection
- Test database schema
- Generate sample integration code

Usage:
    python scripts/integration_helper.py --check-all
    python scripts/integration_helper.py --test-encryption
    python scripts/integration_helper.py --test-ssrf
    python scripts/integration_helper.py --verify-schema
"""

import argparse
import asyncio
import sys
from typing import Optional, Tuple


def check_imports() -> Tuple[bool, list]:
    """Check if all required services are importable."""
    print("🔍 Checking service imports...")
    missing = []
    
    try:
        from services.encryption.envelope_encryption import get_encryption_service
        print("  ✅ Envelope encryption service")
    except ImportError as e:
        missing.append(f"envelope_encryption: {e}")
        print(f"  ❌ Envelope encryption service: {e}")
    
    try:
        from services.prompt_encryption_service import get_prompt_encryption_service
        print("  ✅ Prompt encryption service")
    except ImportError as e:
        missing.append(f"prompt_encryption_service: {e}")
        print(f"  ❌ Prompt encryption service: {e}")
    
    try:
        from services.security.ssrf_protection import (
            validate_url,
            SSRFSafeAsyncTransport
        )
        print("  ✅ SSRF protection service")
    except ImportError as e:
        missing.append(f"ssrf_protection: {e}")
        print(f"  ❌ SSRF protection service: {e}")

    
    try:
        from services.privacy.consent_manager import get_consent_manager
        print("  ✅ Consent manager service")
    except ImportError as e:
        missing.append(f"consent_manager: {e}")
        print(f"  ❌ Consent manager service: {e}")
    
    try:
        from services.retention.retention_policy import get_retention_engine
        print("  ✅ Retention policy engine")
    except ImportError as e:
        missing.append(f"retention_policy: {e}")
        print(f"  ❌ Retention policy engine: {e}")
    
    try:
        from services.gdpr.deletion_orchestrator import get_deletion_orchestrator
        print("  ✅ GDPR deletion orchestrator")
    except ImportError as e:
        missing.append(f"deletion_orchestrator: {e}")
        print(f"  ❌ GDPR deletion orchestrator: {e}")
    
    return len(missing) == 0, missing


async def test_encryption():
    """Test encryption service."""
    print("\n🔐 Testing Encryption Service...")
    
    try:
        from services.encryption.envelope_encryption import get_encryption_service
        
        svc = get_encryption_service()
        test_data = "Test prompt data - sensitive information"
        tenant_id = "org_test_123"
        
        # Test encryption
        print(f"  📝 Encrypting test data (tenant: {tenant_id})...")
        encrypted = svc.encrypt(test_data, tenant_id=tenant_id)
        print(f"  ✅ Encryption successful")
        print(f"     Version: {encrypted.version}")
        print(f"     Encrypted length: {len(encrypted.ciphertext)} bytes")
        
        # Test decryption
        print(f"  🔓 Decrypting data...")
        decrypted = svc.decrypt(encrypted, tenant_id=tenant_id)
        
        if decrypted == test_data:
            print(f"  ✅ Decryption successful - data matches")
            return True
        else:
            print(f"  ❌ Decryption failed - data mismatch")
            return False
            
    except Exception as e:
        print(f"  ❌ Encryption test failed: {e}")
        import traceback
        traceback.print_exc()
        return False


def test_ssrf_protection():
    """Test SSRF protection."""
    print("\n🛡️  Testing SSRF Protection...")
    
    try:
        from services.security.ssrf_protection import (
            validate_url,
            SSRFProtectionError
        )
        
        # Test cases
        test_cases = [
            ("https://api.openai.com/v1/models", True, "OpenAI API"),
            ("https://api.anthropic.com/v1/messages", True, "Anthropic API"),
            ("http://169.254.169.254/latest/meta-data/", False, "AWS metadata"),
            ("http://10.0.0.1/admin", False, "Private IP"),
            ("http://localhost:8080", False, "Localhost"),
            ("http://metadata.google.internal/", False, "GCP metadata"),
        ]
        
        passed = 0
        failed = 0
        
        for url, should_pass, description in test_cases:
            try:
                validate_url(url)
                if should_pass:
                    print(f"  ✅ PASS: {description} - allowed")
                    passed += 1
                else:
                    print(f"  ❌ FAIL: {description} - should be blocked but allowed")
                    failed += 1
            except SSRFProtectionError as e:
                if not should_pass:
                    print(f"  ✅ PASS: {description} - blocked ({e})")
                    passed += 1
                else:
                    print(f"  ❌ FAIL: {description} - should be allowed but blocked")
                    failed += 1
        
        print(f"\n  📊 Results: {passed} passed, {failed} failed")
        return failed == 0
        
    except Exception as e:
        print(f"  ❌ SSRF test failed: {e}")
        import traceback
        traceback.print_exc()
        return False



async def verify_database_schema():
    """Verify database schema has required tables and columns."""
    print("\n🗄️  Verifying Database Schema...")
    
    try:
        from sqlalchemy import create_engine, inspect
        import os
        
        db_url = os.getenv("DATABASE_URL")
        if not db_url:
            print("  ⚠️  DATABASE_URL not set - skipping schema verification")
            return None
        
        print(f"  🔗 Connecting to database...")
        engine = create_engine(db_url)
        inspector = inspect(engine)
        
        # Check tables
        required_tables = ["legal_holds", "deletion_audit", "ai_provider_audit"]
        existing_tables = inspector.get_table_names()
        
        print(f"\n  📋 Checking tables...")
        tables_ok = True
        for table in required_tables:
            if table in existing_tables:
                print(f"    ✅ {table}")
            else:
                print(f"    ❌ {table} - MISSING")
                tables_ok = False
        
        # Check columns
        print(f"\n  📋 Checking prompt_analyses columns...")
        required_columns = [
            "encrypted_raw_prompt",
            "encrypted_best_prompt",
            "encryption_version"
        ]
        
        if "prompt_analyses" in existing_tables:
            columns = [col["name"] for col in inspector.get_columns("prompt_analyses")]
            columns_ok = True
            for col in required_columns:
                if col in columns:
                    print(f"    ✅ {col}")
                else:
                    print(f"    ❌ {col} - MISSING")
                    columns_ok = False
        else:
            print(f"    ❌ prompt_analyses table not found")
            columns_ok = False
        
        result = tables_ok and columns_ok
        if result:
            print(f"\n  ✅ Schema verification passed")
        else:
            print(f"\n  ❌ Schema verification failed - run migration")
        
        return result
        
    except Exception as e:
        print(f"  ❌ Schema verification failed: {e}")
        import traceback
        traceback.print_exc()
        return False


def generate_integration_examples():
    """Generate code examples for integration."""
    print("\n📝 Integration Code Examples")
    print("=" * 60)
    
    print("\n1️⃣  ENCRYPT PROMPTS (database/service.py):")
    print("-" * 60)
    print("""
from services.prompt_encryption_service import get_prompt_encryption_service

async def save_prompt_analysis(self, req_data, res_data, user_id, tenant_key):
    # Get encryption service
    enc_svc = get_prompt_encryption_service()
    tenant_id = tenant_key or str(user_id)
    
    # Encrypt sensitive fields
    encrypted_fields = enc_svc.encrypt_prompt_fields(
        raw_prompt=req_data.get("raw_prompt"),
        best_prompt=res_data.get("best_prompt"),
        tenant_id=tenant_id
    )
    
    # Create analysis with encrypted fields
    analysis = PromptAnalysis(
        user_id=user_id,
        tenant_key=tenant_key,
        raw_prompt=req_data.get("raw_prompt"),  # Keep for backward compat
        encrypted_raw_prompt=encrypted_fields.get("encrypted_raw_prompt"),
        encrypted_best_prompt=encrypted_fields.get("encrypted_best_prompt"),
        encryption_version="v2",
        # ... rest of fields
    )
    
    self.db.add(analysis)
    await self.db.commit()
    return analysis
""")

    
    print("\n2️⃣  DECRYPT PROMPTS (routers/optimize.py):")
    print("-" * 60)
    print("""
from services.prompt_encryption_service import get_prompt_encryption_service

async def get_analysis(analysis_id: int, user_id: int):
    enc_svc = get_prompt_encryption_service()
    
    # Fetch from database
    analysis = await db.get(PromptAnalysis, analysis_id)
    
    # Decrypt with fallback to plaintext
    raw_prompt = enc_svc.get_prompt_with_fallback(
        analysis,
        field_name="raw_prompt",
        tenant_id=str(user_id)
    )
    
    best_prompt = enc_svc.get_prompt_with_fallback(
        analysis,
        field_name="best_prompt",
        tenant_id=str(user_id)
    )
    
    return {"raw_prompt": raw_prompt, "best_prompt": best_prompt}
""")
    
    print("\n3️⃣  SSRF PROTECTION (services/llm/openai_service.py):")
    print("-" * 60)
    print("""
from services.security.ssrf_protection import SSRFSafeAsyncTransport
from services.privacy.consent_manager import get_consent_manager
import hashlib

async def generate_completion(self, prompt, user_id, workspace_id, request_id):
    # Check consent
    consent_mgr = get_consent_manager()
    allowed, reason = await consent_mgr.check_ai_processing_allowed(
        user_id=str(user_id),
        workspace_id=workspace_id
    )
    if not allowed:
        raise HTTPException(403, detail=reason)
    
    # Use SSRF-safe transport
    async with httpx.AsyncClient(transport=SSRFSafeAsyncTransport()) as client:
        response = await client.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            json={"model": "gpt-4o", "messages": [{"role": "user", "content": prompt}]}
        )
    
    # Audit log
    await self._log_to_ai_provider_audit(
        request_id=request_id,
        user_id=user_id,
        provider="openai",
        model="gpt-4o",
        prompt_hash=hashlib.sha256(prompt.encode()).hexdigest(),
        input_tokens=response.json()["usage"]["prompt_tokens"],
        output_tokens=response.json()["usage"]["completion_tokens"]
    )
    
    return response.json()
""")
    
    print("\n" + "=" * 60)
    print("✅ Copy these examples to integrate the services")
    print("=" * 60)


async def run_all_checks():
    """Run all verification checks."""
    print("\n" + "=" * 60)
    print("🚀 SECURITY HARDENING - INTEGRATION VERIFICATION")
    print("=" * 60)
    
    results = {}
    
    # Check imports
    imports_ok, missing = check_imports()
    results["imports"] = imports_ok
    
    # Test encryption
    if imports_ok:
        results["encryption"] = await test_encryption()
        results["ssrf"] = test_ssrf_protection()
        results["schema"] = await verify_database_schema()
    else:
        print(f"\n⚠️  Skipping tests due to import errors")
        results["encryption"] = None
        results["ssrf"] = None
        results["schema"] = None
    
    # Summary
    print("\n" + "=" * 60)
    print("📊 VERIFICATION SUMMARY")
    print("=" * 60)
    
    for check, result in results.items():
        if result is True:
            print(f"  ✅ {check.upper()}: PASSED")
        elif result is False:
            print(f"  ❌ {check.upper()}: FAILED")
        elif result is None:
            print(f"  ⚠️  {check.upper()}: SKIPPED")
    
    all_passed = all(r in [True, None] for r in results.values())
    
    if all_passed:
        print("\n✅ All checks passed! Ready for integration.")
    else:
        print("\n❌ Some checks failed. Review errors above.")
    
    return all_passed


def main():
    parser = argparse.ArgumentParser(description="Security Hardening Integration Helper")
    parser.add_argument("--check-all", action="store_true", help="Run all verification checks")
    parser.add_argument("--test-encryption", action="store_true", help="Test encryption only")
    parser.add_argument("--test-ssrf", action="store_true", help="Test SSRF protection only")
    parser.add_argument("--verify-schema", action="store_true", help="Verify database schema")
    parser.add_argument("--generate-examples", action="store_true", help="Generate integration code examples")
    
    args = parser.parse_args()
    
    if args.check_all:
        success = asyncio.run(run_all_checks())
        sys.exit(0 if success else 1)
    elif args.test_encryption:
        success = asyncio.run(test_encryption())
        sys.exit(0 if success else 1)
    elif args.test_ssrf:
        success = test_ssrf_protection()
        sys.exit(0 if success else 1)
    elif args.verify_schema:
        success = asyncio.run(verify_database_schema())
        sys.exit(0 if success is True else 1)
    elif args.generate_examples:
        generate_integration_examples()
        sys.exit(0)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
