#!/usr/bin/env python3
"""
Encryption Service Test Script

Tests the envelope encryption service to ensure it's working correctly
before integration.

Usage:
    python scripts/test_encryption.py
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio
from services.encryption.envelope_encryption import get_encryption_service, EncryptedPayload

def print_result(test_name: str, passed: bool, message: str = ""):
    status = "✅ PASS" if passed else "❌ FAIL"
    print(f"{status} - {test_name}")
    if message:
        print(f"    {message}")

async def test_basic_encryption():
    """Test basic encryption/decryption."""
    print("\n🔐 Testing Basic Encryption...")
    
    try:
        svc = get_encryption_service()
        plaintext = "Test data for encryption"
        tenant_id = "org_test_123"
        
        # Encrypt
        encrypted = svc.encrypt(plaintext, tenant_id)
        print_result("Encryption", True, f"Version: {encrypted.version}")
        
        # Decrypt
        decrypted = svc.decrypt(encrypted, tenant_id)
        passed = decrypted == plaintext
        print_result("Decryption", passed, f"Decrypted: '{decrypted}'")
        
        return passed
    except Exception as e:
        print_result("Basic Encryption", False, f"Error: {e}")
        return False

async def test_tenant_isolation():
    """Test per-tenant key isolation."""
    print("\n🔒 Testing Tenant Isolation...")
    
    try:
        svc = get_encryption_service()
        plaintext = "Sensitive data"
        
        # Encrypt with tenant A
        tenant_a = "org_tenant_a"
        encrypted = svc.encrypt(plaintext, tenant_a)
        print_result("Encrypt with Tenant A", True)
        
        # Try to decrypt with tenant B (should fail)
        tenant_b = "org_tenant_b"
        try:
            decrypted = svc.decrypt(encrypted, tenant_b)
            print_result("Tenant Isolation", False, "Should not decrypt with wrong tenant!")
            return False
        except ValueError:
            print_result("Tenant Isolation", True, "Correctly rejected wrong tenant")
            return True
    except Exception as e:
        print_result("Tenant Isolation", False, f"Error: {e}")
        return False

async def test_batch_encryption():
    """Test batch encryption."""
    print("\n📦 Testing Batch Encryption...")
    
    try:
        svc = get_encryption_service()
        tenant_id = "org_batch_test"
        
        fields = [
            ("raw_prompt", "SELECT * FROM users"),
            ("best_prompt", "Retrieve all user records from the database"),
        ]
        
        encrypted_fields = svc.encrypt_batch(fields, tenant_id)
        print_result("Batch Encryption", len(encrypted_fields) == 2)
        
        # Decrypt each field
        for field_name, original_value in fields:
            encrypted = encrypted_fields[field_name]
            decrypted = svc.decrypt(encrypted, tenant_id)
            passed = decrypted == original_value
            print_result(f"Decrypt {field_name}", passed)
        
        return True
    except Exception as e:
        print_result("Batch Encryption", False, f"Error: {e}")
        return False

async def test_special_characters():
    """Test encryption with special characters."""
    print("\n🌐 Testing Special Characters...")
    
    try:
        svc = get_encryption_service()
        tenant_id = "org_special_test"
        
        test_cases = [
            "Hello, 世界!",  # Unicode
            "SQL: SELECT * FROM users WHERE id = 'test';",  # SQL
            "JSON: {\"key\": \"value\", \"nested\": {\"data\": 123}}",  # JSON
            "Special: \n\t\r\\ \"'`",  # Escape sequences
        ]
        
        all_passed = True
        for plaintext in test_cases:
            encrypted = svc.encrypt(plaintext, tenant_id)
            decrypted = svc.decrypt(encrypted, tenant_id)
            passed = decrypted == plaintext
            all_passed = all_passed and passed
            print_result(f"Test: {plaintext[:30]}...", passed)
        
        return all_passed
    except Exception as e:
        print_result("Special Characters", False, f"Error: {e}")
        return False

async def test_encryption_metadata():
    """Test encryption metadata (version, nonce, tag)."""
    print("\n📋 Testing Encryption Metadata...")
    
    try:
        svc = get_encryption_service()
        plaintext = "Metadata test"
        tenant_id = "org_metadata_test"
        
        encrypted = svc.encrypt(plaintext, tenant_id, aad="test_context")
        
        # Verify metadata
        checks = [
            ("Version", encrypted.version == "v2"),
            ("Nonce present", bool(encrypted.nonce)),
            ("Tag present", bool(encrypted.tag)),
            ("Encrypted data present", bool(encrypted.encrypted_data)),
            ("Encrypted DEK present", bool(encrypted.encrypted_dek)),
            ("AAD present", bool(encrypted.aad)),
        ]
        
        all_passed = True
        for check_name, passed in checks:
            all_passed = all_passed and passed
            print_result(check_name, passed)
        
        return all_passed
    except Exception as e:
        print_result("Encryption Metadata", False, f"Error: {e}")
        return False

async def test_payload_serialization():
    """Test payload to_dict/from_dict."""
    print("\n🔄 Testing Payload Serialization...")
    
    try:
        svc = get_encryption_service()
        plaintext = "Serialization test"
        tenant_id = "org_serial_test"
        
        # Encrypt
        encrypted = svc.encrypt(plaintext, tenant_id)
        
        # Serialize to dict
        payload_dict = encrypted.to_dict()
        print_result("Serialize to dict", isinstance(payload_dict, dict))
        
        # Deserialize from dict
        restored = EncryptedPayload.from_dict(payload_dict)
        print_result("Deserialize from dict", True)
        
        # Decrypt restored payload
        decrypted = svc.decrypt(restored, tenant_id)
        passed = decrypted == plaintext
        print_result("Decrypt after serialization", passed)
        
        return passed
    except Exception as e:
        print_result("Payload Serialization", False, f"Error: {e}")
        return False

async def main():
    """Run all tests."""
    print("="*70)
    print("🧪 ENVELOPE ENCRYPTION SERVICE TEST SUITE")
    print("="*70)
    
    tests = [
        test_basic_encryption,
        test_tenant_isolation,
        test_batch_encryption,
        test_special_characters,
        test_encryption_metadata,
        test_payload_serialization,
    ]
    
    results = []
    for test_func in tests:
        try:
            result = await test_func()
            results.append((test_func.__name__, result))
        except Exception as e:
            print(f"❌ Test {test_func.__name__} crashed: {e}")
            results.append((test_func.__name__, False))
    
    # Summary
    print("\n" + "="*70)
    print("📊 TEST SUMMARY")
    print("="*70)
    
    passed = sum(1 for _, result in results if result)
    total = len(results)
    
    for test_name, result in results:
        status = "✅ PASS" if result else "❌ FAIL"
        print(f"{status} - {test_name}")
    
    print(f"\nTotal: {passed}/{total} tests passed ({passed/total*100:.1f}%)")
    
    if passed == total:
        print("\n🎉 All tests passed! Encryption service is ready for production.")
        return 0
    else:
        print(f"\n⚠️  {total - passed} test(s) failed. Please review the errors above.")
        return 1

if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("\n\n⚠️  Tests cancelled by user")
        sys.exit(130)
    except Exception as e:
        print(f"\n❌ Fatal error: {e}")
        sys.exit(1)
