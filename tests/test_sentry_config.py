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


# Task 9.2: Tests for staging payment key validation
def test_staging_accepts_razorpay_test_keys():
    """Verify that staging environment accepts Razorpay test keys (rzp_test_)."""
    mock_env = {
        "ENV": "staging",
        "SECRET_KEY": "a" * 32,
        "AUDIT_LOG_HMAC_SECRET": "b" * 32,
        "RAZORPAY_KEY_ID": "rzp_test_AbCdEfGhIj1234567890",
        "STRIPE_SECRET_KEY": "sk_test_12345",
        "SENTRY_DSN": "https://abc@o123.ingest.sentry.io/456",
    }
    with patch.dict(os.environ, mock_env, clear=True):
        # Should not raise any exceptions
        validate_startup_secrets()


def test_staging_accepts_stripe_test_keys():
    """Verify that staging environment accepts Stripe test keys (sk_test_)."""
    mock_env = {
        "ENV": "staging",
        "SECRET_KEY": "a" * 32,
        "AUDIT_LOG_HMAC_SECRET": "b" * 32,
        "RAZORPAY_KEY_ID": "rzp_test_12345",
        "STRIPE_SECRET_KEY": "sk_test_AbCdEfGhIjKlMnOpQrStUvWxYz1234567890",
        "SENTRY_DSN": "https://abc@o123.ingest.sentry.io/456",
    }
    with patch.dict(os.environ, mock_env, clear=True):
        # Should not raise any exceptions
        validate_startup_secrets()


def test_staging_rejects_razorpay_placeholder():
    """Verify that staging environment rejects placeholder Razorpay keys."""
    mock_env = {
        "ENV": "staging",
        "SECRET_KEY": "a" * 32,
        "AUDIT_LOG_HMAC_SECRET": "b" * 32,
        "RAZORPAY_KEY_ID": "REPLACE_WITH_SECRET_FROM_VAULT",
        "STRIPE_SECRET_KEY": "sk_test_12345",
        "SENTRY_DSN": "https://abc@o123.ingest.sentry.io/456",
    }
    with patch.dict(os.environ, mock_env, clear=True):
        with pytest.raises(RuntimeError) as exc_info:
            validate_startup_secrets()
        assert "RAZORPAY_KEY_ID in staging must be either a live key" in str(exc_info.value)


def test_staging_rejects_stripe_placeholder():
    """Verify that staging environment rejects placeholder Stripe keys."""
    mock_env = {
        "ENV": "staging",
        "SECRET_KEY": "a" * 32,
        "AUDIT_LOG_HMAC_SECRET": "b" * 32,
        "RAZORPAY_KEY_ID": "rzp_test_12345",
        "STRIPE_SECRET_KEY": "REPLACE_WITH_SECRET_FROM_VAULT",
        "SENTRY_DSN": "https://abc@o123.ingest.sentry.io/456",
    }
    with patch.dict(os.environ, mock_env, clear=True):
        with pytest.raises(RuntimeError) as exc_info:
            validate_startup_secrets()
        assert "STRIPE_SECRET_KEY in staging must be either a live key" in str(exc_info.value)


def test_production_rejects_razorpay_test_keys():
    """Verify that production environment rejects Razorpay test keys (regression guard)."""
    mock_env = {
        "ENV": "production",
        "SECRET_KEY": "a" * 32,
        "AUDIT_LOG_HMAC_SECRET": "b" * 32,
        "RAZORPAY_KEY_ID": "rzp_test_12345",
        "STRIPE_SECRET_KEY": "sk_live_12345",
        "SENTRY_DSN": "https://abc@o123.ingest.sentry.io/456",
    }
    with patch.dict(os.environ, mock_env, clear=True):
        with pytest.raises(RuntimeError) as exc_info:
            validate_startup_secrets()
        assert "RAZORPAY_KEY_ID appears to be a TEST key" in str(exc_info.value)


def test_production_rejects_stripe_test_keys():
    """Verify that production environment rejects Stripe test keys (regression guard)."""
    mock_env = {
        "ENV": "production",
        "SECRET_KEY": "a" * 32,
        "AUDIT_LOG_HMAC_SECRET": "b" * 32,
        "RAZORPAY_KEY_ID": "rzp_live_12345",
        "STRIPE_SECRET_KEY": "sk_test_12345",
        "SENTRY_DSN": "https://abc@o123.ingest.sentry.io/456",
    }
    with patch.dict(os.environ, mock_env, clear=True):
        with pytest.raises(RuntimeError) as exc_info:
            validate_startup_secrets()
        assert "STRIPE_SECRET_KEY is a TEST key in a production environment" in str(exc_info.value)
