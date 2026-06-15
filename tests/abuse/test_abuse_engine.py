"""
Tests — Abuse Engine

Covers:
  - Multi-account farming detection
  - Payment failure velocity
  - VPN + new account combo
  - Promo abuse
  - WebSocket flooding
  - Score-to-action mapping
  - Device fingerprinting consistency
"""
import asyncio
import pytest
from decimal import Decimal
from unittest.mock import AsyncMock, patch, MagicMock

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.abuse.abuse_engine import AbuseEngine, AbuseCheckInput, DEVICE_FARM_LIMIT


class MockRedis:
    """In-memory Redis mock for testing."""

    def __init__(self):
        self._sets: dict[str, set] = {}
        self._counters: dict[str, int] = {}
        self._zsets: dict[str, list] = {}

    async def scard(self, key):
        return len(self._sets.get(key, set()))

    async def sadd(self, key, *members):
        self._sets.setdefault(key, set()).update(members)

    async def expire(self, key, ttl):
        pass

    async def sismember(self, key, member):
        return member in self._sets.get(key, set())

    async def get(self, key):
        return str(self._counters.get(key, 0))

    async def incr(self, key):
        self._counters[key] = self._counters.get(key, 0) + 1
        return self._counters[key]

    async def zremrangebyscore(self, key, min_, max_):
        pass

    async def zadd(self, key, mapping):
        self._zsets.setdefault(key, []).extend(mapping.values())

    async def zcard(self, key):
        return len(self._zsets.get(key, []))

    def pipeline(self):
        return self


def _make_healthy_wrapper(mock_redis: MockRedis):
    """Return a fake redis wrapper that reports healthy and returns our MockRedis."""
    wrapper = MagicMock()
    wrapper.health.is_available = True
    wrapper.get_raw_client = MagicMock(return_value=mock_redis)
    return wrapper


@pytest.fixture
def engine():
    e = AbuseEngine()
    return e


class TestAbuseScoring:
    @pytest.mark.asyncio
    async def test_clean_user_is_allowed(self, engine):
        """Normal user with fresh device should pass all checks."""
        redis = MockRedis()
        engine._redis = redis
        with patch("services.redis_client_wrapper.get_redis_wrapper", return_value=_make_healthy_wrapper(redis)):
            result = await engine.check(AbuseCheckInput(
                user_id="u1",
                device_hash="clean_device",
                account_age_seconds=30 * 86400,
                event_type="request",
            ))
        assert result.allowed is True
        assert result.action == "allow"
        assert result.risk_score < 40

    @pytest.mark.asyncio
    async def test_multi_account_farming_detected(self, engine):
        """Device with 5+ accounts should trigger farming signal."""
        redis = MockRedis()
        engine._redis = redis
        redis._sets["device_accounts:evil_device"] = {f"user_{j}" for j in range(DEVICE_FARM_LIMIT + 2)}
        with patch("services.redis_client_wrapper.get_redis_wrapper", return_value=_make_healthy_wrapper(redis)):
            result = await engine.check(AbuseCheckInput(
                user_id="u_new",
                device_hash="evil_device",
                event_type="request",
            ))
        assert any("multi_account_farm" in s for s in result.signals)
        assert result.risk_score >= 35

    @pytest.mark.asyncio
    async def test_vpn_new_account_flagged(self, engine):
        redis = MockRedis()
        engine._redis = redis
        with patch("services.redis_client_wrapper.get_redis_wrapper", return_value=_make_healthy_wrapper(redis)):
            result = await engine.check(AbuseCheckInput(
                user_id="u_vpn",
                device_hash="vpn_dev",
                is_vpn=True,
                account_age_seconds=300,
                event_type="request",
            ))
        assert "vpn_new_account_combo" in result.signals
        assert result.risk_score >= 20

    @pytest.mark.asyncio
    async def test_promo_abuse_on_same_device(self, engine):
        redis = MockRedis()
        engine._redis = redis
        redis._counters["promo_uses:promo_device:LAUNCH50"] = 2
        with patch("services.redis_client_wrapper.get_redis_wrapper", return_value=_make_healthy_wrapper(redis)):
            result = await engine.check(AbuseCheckInput(
                user_id="u_promo",
                device_hash="promo_device",
                event_type="promo_use",
                promo_code="LAUNCH50",
            ))
        assert any("promo_abuse" in s for s in result.signals)
        assert result.risk_score >= 40

    @pytest.mark.asyncio
    async def test_high_risk_is_blocked(self, engine):
        redis = MockRedis()
        engine._redis = redis
        for i in range(10):
            redis._sets.setdefault("device_accounts:max_risk", set()).add(f"u{i}")
        redis._counters["promo_uses:max_risk:CODE"] = 5
        with patch("services.redis_client_wrapper.get_redis_wrapper", return_value=_make_healthy_wrapper(redis)):
            result = await engine.check(AbuseCheckInput(
                user_id="umax",
                device_hash="max_risk",
                is_vpn=True,
                account_age_seconds=100,
                event_type="promo_use",
                promo_code="CODE",
            ))
        assert result.allowed is False
        assert result.action in ("captcha", "disable_streaming", "block")


class TestDeviceFingerprint:
    def test_same_inputs_produce_same_hash(self):
        h1 = AbuseEngine.fingerprint_device("Mozilla/5.0", "en-US", "Linux x86_64")
        h2 = AbuseEngine.fingerprint_device("Mozilla/5.0", "en-US", "Linux x86_64")
        assert h1 == h2

    def test_different_ua_different_hash(self):
        h1 = AbuseEngine.fingerprint_device("Chrome/120", "en-US", "Win32")
        h2 = AbuseEngine.fingerprint_device("Firefox/120", "en-US", "Win32")
        assert h1 != h2

    def test_hash_is_32_chars(self):
        h = AbuseEngine.fingerprint_device("UA", "lang", "platform")
        assert len(h) == 32


class TestScoreToAction:
    @pytest.mark.parametrize("score,expected_action", [
        (0,   "allow"),
        (39,  "allow"),
        (40,  "throttle"),
        (59,  "throttle"),
        (60,  "captcha"),
        (74,  "captcha"),
        (75,  "disable_streaming"),
        (89,  "disable_streaming"),
        (90,  "block"),
        (100, "block"),
    ])
    def test_score_to_action_mapping(self, score, expected_action):
        action = AbuseEngine._score_to_action(score)
        assert action == expected_action
