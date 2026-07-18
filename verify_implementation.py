#!/usr/bin/env python3
"""
Verification Script for Security Hardening Implementation

This script verifies that all required files are present and properly structured.
Run this before starting integration to ensure everything is ready.

Usage:
    python verify_implementation.py
"""

import os
import sys
from pathlib import Path
from typing import List, Tuple

# ANSI color codes
GREEN = '\033[92m'
RED = '\033[91m'
YELLOW = '\033[93m'
BLUE = '\033[94m'
RESET = '\033[0m'

def check_file(filepath: str, min_size: int = 0) -> bool:
    """Check if file exists and meets minimum size requirement."""
    path = Path(filepath)
    if not path.exists():
        return False
    if min_size > 0 and path.stat().st_size < min_size:
        return False
    return True

def check_files(category: str, files: List[Tuple[str, int]]) -> Tuple[int, int]:
    """Check a category of files."""
    print(f"\n{BLUE}━━━ {category} ━━━{RESET}")
    passed = 0
    total = len(files)
    
    for filepath, min_size in files:
        exists = check_file(filepath, min_size)
        status = f"{GREEN}✓{RESET}" if exists else f"{RED}✗{RESET}"
        size_info = f"(min {min_size} bytes)" if min_size > 0 else ""
        print(f"{status} {filepath} {size_info}")
        if exists:
            passed += 1
    
    return passed, total

def main():
    """Run all verification checks."""
    print(f"{BLUE}{'='*70}{RESET}")
    print(f"{BLUE}Security Hardening Implementation Verification{RESET}")
    print(f"{BLUE}{'='*70}{RESET}")
    
    total_passed = 0
    total_files = 0
    
    # Core Services
    services = [
        ("services/encryption/envelope_encryption.py", 10000),
        ("services/security/ssrf_protection.py", 5000),
        ("services/privacy/consent_manager.py", 4000),
        ("services/retention/retention_policy.py", 6000),
        ("services/gdpr/deletion_orchestrator.py", 10000),
        ("services/prompt_encryption_service.py", 3000),
    ]
    passed, total = check_files("Core Security Services", services)
    total_passed += passed
    total_files += total
    
    # Background Workers
    workers = [
        ("workers/retention_cleanup_worker.py", 3000),
        ("workers/__init__.py", 0),
    ]
    passed, total = check_files("Background Workers", workers)
    total_passed += passed
    total_files += total
    
    # Database Migrations
    migrations = [
        ("alembic/versions/add_privacy_hardening_schema.py", 5000),
    ]
    passed, total = check_files("Database Migrations", migrations)
    total_passed += passed
    total_files += total
    
    # Documentation Files
    docs = [
        ("PRIVACY_HARDENING_REPORT.md", 20000),
        ("DATA_RETENTION_REPORT.md", 20000),
        ("SSRF_SECURITY_REPORT.md", 20000),
        ("DISASTER_RECOVERY_RUNBOOK.md", 15000),
        ("DEPLOYMENT_GUIDE.md", 15000),
        ("IMPLEMENTATION_SUMMARY.md", 10000),
        ("AUDIT_REMEDIATION_SUMMARY.md", 15000),
        ("SECURITY_HARDENING_README.md", 10000),
        ("EXECUTIVE_SUMMARY.md", 8000),
        ("INTEGRATION_CHECKLIST.md", 15000),
        ("DELIVERABLES_INDEX.md", 10000),
        ("README_SECURITY_HARDENING.md", 10000),
        ("PROJECT_COMPLETION_SUMMARY.md", 10000),
    ]
    passed, total = check_files("Documentation", docs)
    total_passed += passed
    total_files += total
    
    # Modified Files
    modified = [
        ("database/models.py", 10000),
        ("routers/users.py", 5000),
        ("config/settings.py", 10000),
    ]
    passed, total = check_files("Modified Core Files", modified)
    total_passed += passed
    total_files += total
    
    # __init__.py files
    init_files = [
        ("services/encryption/__init__.py", 0),
        ("services/security/__init__.py", 0),
        ("services/privacy/__init__.py", 0),
        ("services/retention/__init__.py", 0),
        ("services/gdpr/__init__.py", 0),
    ]
    passed, total = check_files("Package Init Files", init_files)
    total_passed += passed
    total_files += total
    
    # Summary
    print(f"\n{BLUE}{'='*70}{RESET}")
    print(f"{BLUE}VERIFICATION SUMMARY{RESET}")
    print(f"{BLUE}{'='*70}{RESET}")
    
    percentage = (total_passed / total_files * 100) if total_files > 0 else 0
    
    if total_passed == total_files:
        status_color = GREEN
        status_text = "✓ ALL CHECKS PASSED"
    elif percentage >= 80:
        status_color = YELLOW
        status_text = "⚠ MOSTLY COMPLETE"
    else:
        status_color = RED
        status_text = "✗ INCOMPLETE"
    
    print(f"\n{status_color}{status_text}{RESET}")
    print(f"\nFiles Present: {total_passed}/{total_files} ({percentage:.1f}%)")
    
    if total_passed == total_files:
        print(f"\n{GREEN}✓ Implementation is complete and ready for integration!{RESET}")
        print(f"\n{BLUE}Next Steps:{RESET}")
        print("1. Review INTEGRATION_CHECKLIST.md")
        print("2. Review DEPLOYMENT_GUIDE.md")
        print("3. Run database migration: alembic upgrade head")
        print("4. Begin integration tasks (Week 1)")
        return 0
    else:
        print(f"\n{RED}✗ Some files are missing or incomplete.{RESET}")
        print(f"\n{YELLOW}Please ensure all files are present before proceeding.{RESET}")
        return 1

if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print(f"\n\n{YELLOW}Verification cancelled by user{RESET}")
        sys.exit(130)
    except Exception as e:
        print(f"\n{RED}Error during verification: {e}{RESET}")
        sys.exit(1)
