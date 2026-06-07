import os
import pytest
from unittest.mock import patch
from secure_config import validate_startup_secrets

def test_sentry_config_passes_in_development():
    """Verify that in non-production, missing or placeholder Sentry DSN does not cause startup failures."""
    mock_env = {
        "ENV": "development",
        "SECRET_KEY": "a" * 32,
        "AUDIT_LOG_HMAC_SECRET": "b" * 32,
        "RAZORPAY_KEY_ID": "rzp_test_12345",
        "STRIPE_SECRET_KEY": "sk_test_12345",
        "SENTRY_DSN": "",  # Empty Sentry DSN
    }
    with patch.dict(os.environ, mock_env, clear=True):
        # Should not raise any exceptions
        validate_startup_secrets()

def test_sentry_config_fails_in_production_if_missing():
    """Verify that in production, missing Sentry DSN causes a RuntimeError."""
    mock_env = {
        "ENV": "production",
        "SECRET_KEY": "a" * 32,
        "AUDIT_LOG_HMAC_SECRET": "b" * 32,
        "RAZORPAY_KEY_ID": "rzp_live_12345",
        "STRIPE_SECRET_KEY": "sk_live_12345",
        "SENTRY_DSN": "",  # Missing Sentry DSN in prod
    }
    with patch.dict(os.environ, mock_env, clear=True):
        with pytest.raises(RuntimeError) as exc_info:
            validate_startup_secrets()
        assert "SENTRY_DSN is not set" in str(exc_info.value)

def test_sentry_config_fails_in_production_if_placeholder():
    """Verify that in production, placeholder Sentry DSN causes a RuntimeError."""
    mock_env = {
        "ENV": "production",
        "SECRET_KEY": "a" * 32,
        "AUDIT_LOG_HMAC_SECRET": "b" * 32,
        "RAZORPAY_KEY_ID": "rzp_live_12345",
        "STRIPE_SECRET_KEY": "sk_live_12345",
        "SENTRY_DSN": "replace_with_sentry_dsn",  # Placeholder Sentry DSN
    }
    with patch.dict(os.environ, mock_env, clear=True):
        with pytest.raises(RuntimeError) as exc_info:
            validate_startup_secrets()
        assert "SENTRY_DSN appears to be a placeholder" in str(exc_info.value)

def test_sentry_config_passes_in_production_if_valid():
    """Verify that in production, a valid Sentry DSN passes validation."""
    mock_env = {
        "ENV": "production",
        "SECRET_KEY": "a" * 32,
        "AUDIT_LOG_HMAC_SECRET": "b" * 32,
        "RAZORPAY_KEY_ID": "rzp_live_12345",
        "STRIPE_SECRET_KEY": "sk_live_12345",
        "SENTRY_DSN": "https://abc@o123.ingest.sentry.io/456",  # Valid DSN
    }
    with patch.dict(os.environ, mock_env, clear=True):
        # Should pass without raising RuntimeError
        validate_startup_secrets()
