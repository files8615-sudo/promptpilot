"""
tests/test_dr_orchestrator.py
==============================
Pytest test-suite for the Disaster-Recovery orchestration layer.

Covers:
    - RPO / RTO validator logic
    - RedisMemoryFallback (get/set/delete + TTL expiry)
    - run_full_validation report structure
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Imports under test
# ---------------------------------------------------------------------------
from services.disaster_recovery.dr_orchestrator import RPORTOValidator
from services.disaster_recovery.redis_dr import RedisMemoryFallback


# ===========================================================================
# RPO Validation
# ===========================================================================

class TestRPOValidator:
    """Tests for RPORTOValidator.validate_rpo()."""

    def setup_method(self) -> None:
        self.validator = RPORTOValidator()
        # Ensure deterministic targets regardless of env vars
        self.validator.RPO_TARGET_SECONDS = 300
        self.validator.RTO_TARGET_SECONDS = 900

    def test_rpo_validator_pass(self) -> None:
        """Backup age of 240s is within 300s target → must return True."""
        assert self.validator.validate_rpo(240) is True

    def test_rpo_validator_pass_exact_boundary(self) -> None:
        """Backup age equal to the target (300s) should still pass."""
        assert self.validator.validate_rpo(300) is True

    def test_rpo_validator_fail(self) -> None:
        """Backup age of 400s exceeds the 300s target → must return False."""
        assert self.validator.validate_rpo(400) is False

    def test_rpo_validator_fail_large_value(self) -> None:
        """Very old backup (e.g. 1 day) should fail."""
        assert self.validator.validate_rpo(86400) is False


# ===========================================================================
# RTO Validation
# ===========================================================================

class TestRTOValidator:
    """Tests for RPORTOValidator.validate_rto()."""

    def setup_method(self) -> None:
        self.validator = RPORTOValidator()
        self.validator.RPO_TARGET_SECONDS = 300
        self.validator.RTO_TARGET_SECONDS = 900

    def test_rto_validator_pass(self) -> None:
        """Restore duration of 600s is within 900s target → must return True."""
        assert self.validator.validate_rto(600) is True

    def test_rto_validator_pass_exact_boundary(self) -> None:
        """Restore duration equal to the target (900s) should still pass."""
        assert self.validator.validate_rto(900) is True

    def test_rto_validator_fail(self) -> None:
        """Restore duration of 1000s exceeds the 900s target → must return False."""
        assert self.validator.validate_rto(1000) is False

    def test_rto_validator_fail_large_value(self) -> None:
        """Extremely slow restore (3600s) should fail."""
        assert self.validator.validate_rto(3600) is False


# ===========================================================================
# RedisMemoryFallback – get / set / delete
# ===========================================================================

class TestRedisMemoryFallbackGetSetDelete:
    """Tests for the basic CRUD interface of RedisMemoryFallback."""

    def setup_method(self) -> None:
        self.fb = RedisMemoryFallback()

    def test_redis_memory_fallback_get_set(self) -> None:
        """set() then get() should return the stored value."""
        self.fb.set("mykey", "myvalue")
        assert self.fb.get("mykey") == "myvalue"

    def test_get_missing_key_returns_none(self) -> None:
        """Getting a key that was never set returns None."""
        assert self.fb.get("does_not_exist") is None

    def test_set_overwrites_existing_value(self) -> None:
        """set() called twice with the same key should overwrite."""
        self.fb.set("k", "v1")
        self.fb.set("k", "v2")
        assert self.fb.get("k") == "v2"

    def test_delete_existing_key_returns_true(self) -> None:
        """delete() on a present key returns True."""
        self.fb.set("k", "v")
        result = self.fb.delete("k")
        assert result is True
        assert self.fb.get("k") is None

    def test_delete_missing_key_returns_false(self) -> None:
        """delete() on an absent key returns False."""
        assert self.fb.delete("ghost") is False

    def test_set_complex_value(self) -> None:
        """Should support dict values (critical state payloads)."""
        payload = {"plan": "pro", "limit": 100, "active": True}
        self.fb.set("config:tenant:abc", payload)
        assert self.fb.get("config:tenant:abc") == payload


# ===========================================================================
# RedisMemoryFallback – TTL
# ===========================================================================

class TestRedisMemoryFallbackTTL:
    """Tests for TTL handling in RedisMemoryFallback."""

    def setup_method(self) -> None:
        self.fb = RedisMemoryFallback()

    def test_redis_memory_fallback_ttl(self) -> None:
        """
        A key stored with a very short TTL (0.05s) should return None after
        the TTL has elapsed.
        """
        self.fb.set("expiring_key", "temporary_value", ttl=0.05)
        # Key should be accessible immediately
        assert self.fb.get("expiring_key") == "temporary_value"
        # Wait for TTL to expire
        time.sleep(0.1)
        assert self.fb.get("expiring_key") is None

    def test_key_with_no_ttl_does_not_expire(self) -> None:
        """A key without a TTL must survive across the test duration."""
        self.fb.set("persistent_key", "persistent_value")
        time.sleep(0.05)
        assert self.fb.get("persistent_key") == "persistent_value"

    def test_key_with_large_ttl_is_still_accessible(self) -> None:
        """A key with a large TTL (e.g. 3600s) should still be accessible immediately."""
        self.fb.set("long_ttl_key", "value", ttl=3600)
        assert self.fb.get("long_ttl_key") == "value"

    def test_ttl_zero_treated_as_no_expiry(self) -> None:
        """Passing ttl=0 should not expire the key immediately."""
        self.fb.set("zero_ttl", "stays", ttl=0)
        time.sleep(0.05)
        # ttl <= 0 is treated as "no expiry" by the implementation
        assert self.fb.get("zero_ttl") == "stays"


# ===========================================================================
# run_full_validation report structure
# ===========================================================================

class TestFullValidationReportStructure:
    """Tests for RPORTOValidator.run_full_validation() output structure."""

    def setup_method(self) -> None:
        self.validator = RPORTOValidator()
        self.validator.RPO_TARGET_SECONDS = 300
        self.validator.RTO_TARGET_SECONDS = 900

    def _make_backup_result(self, age: float = 240.0) -> dict:
        return {
            "valid": True,
            "file_size_mb": 42.5,
            "checksum_match": True,
            "backup_age_seconds": age,
        }

    def _make_restore_result(self, duration: float = 600.0) -> dict:
        return {
            "success": True,
            "duration_seconds": duration,
            "record_count": 12345,
            "latest_record_at": "2026-01-01T00:00:00",
        }

    def test_full_validation_report_structure(self) -> None:
        """
        run_full_validation should return a dict with the expected top-level keys
        and nested rpo/rto sub-dicts.
        """
        backup = self._make_backup_result(age=240.0)
        restore = self._make_restore_result(duration=600.0)

        report = self.validator.run_full_validation(backup, restore)

        # Top-level required keys
        assert "rpo_pass" in report
        assert "rto_pass" in report
        assert "overall_pass" in report
        assert "rpo" in report
        assert "rto" in report
        assert "backup" in report
        assert "restore" in report
        assert "generated_at" in report

        # Nested rpo/rto structure
        assert "target_seconds" in report["rpo"]
        assert "actual_seconds" in report["rpo"]
        assert "pass" in report["rpo"]
        assert "target_seconds" in report["rto"]
        assert "actual_seconds" in report["rto"]
        assert "pass" in report["rto"]

    def test_full_validation_values_correct_pass(self) -> None:
        """With age=240s and duration=600s, both RPO and RTO should pass."""
        backup = self._make_backup_result(age=240.0)
        restore = self._make_restore_result(duration=600.0)
        report = self.validator.run_full_validation(backup, restore)

        assert report["rpo_pass"] is True
        assert report["rto_pass"] is True
        assert report["overall_pass"] is True

    def test_full_validation_values_correct_fail_rpo(self) -> None:
        """With age=400s, RPO should fail; overall_pass should be False."""
        backup = self._make_backup_result(age=400.0)
        restore = self._make_restore_result(duration=600.0)
        report = self.validator.run_full_validation(backup, restore)

        assert report["rpo_pass"] is False
        assert report["rto_pass"] is True
        assert report["overall_pass"] is False

    def test_full_validation_values_correct_fail_rto(self) -> None:
        """With duration=1000s, RTO should fail; overall_pass should be False."""
        backup = self._make_backup_result(age=240.0)
        restore = self._make_restore_result(duration=1000.0)
        report = self.validator.run_full_validation(backup, restore)

        assert report["rpo_pass"] is True
        assert report["rto_pass"] is False
        assert report["overall_pass"] is False
