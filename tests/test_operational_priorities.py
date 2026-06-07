"""
Test suite for all 7 operational priorities.
Idempotent, async, uses pytest-asyncio + unittest.mock.
Run: pytest tests/test_operational_priorities.py -v
"""
import asyncio
import json
import time
import uuid
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock

import pytest

# ─────────────────────────────────────────────────────────────
# Priority 1 – Cost Intelligence
# ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_cost_record_idempotent():
    from services.cost_intelligence.cost_analytics_service import (
        CostAnalyticsService, RequestCostRecord,
    )

    redis = AsyncMock()
    redis.set = AsyncMock(return_value=True)      # First call
    redis.hgetall = AsyncMock(return_value={b"ema": b"0.0", b"ema_sq": b"0.0"})
    redis.hset = AsyncMock()
    redis.expire = AsyncMock()
    redis.pipeline = MagicMock(return_value=AsyncMock(
        __aenter__=AsyncMock(), __aexit__=AsyncMock(),
        zadd=MagicMock(), zremrangebyscore=MagicMock(), expire=MagicMock(),
        execute=AsyncMock(return_value=[]),
    ))
    redis.zrangebyscore = AsyncMock(return_value=[])
    db = AsyncMock()
    db.execute = AsyncMock()
    db.commit = AsyncMock()

    svc = CostAnalyticsService(redis, db)
    rec = RequestCostRecord(
        request_id="test_req_001",
        org_id="org_a", user_id="user_1",
        provider="openai", model="gpt-4o", tier="standard",
        input_tokens=1000, output_tokens=200,
        provider_cost_usd=0.002, billed_credits=5.0,
        credits_to_usd_rate=0.001,
        cache_hit=False, cache_tier="none",
        routing_downgrade=False, from_model=None,
    )

    assert rec.revenue_usd == pytest.approx(0.005)
    assert rec.profit_usd == pytest.approx(0.003)
    assert rec.margin_pct == pytest.approx(60.0)

    result = await svc.record(rec)
    assert result is True

    # Duplicate
    redis.set = AsyncMock(return_value=None)  # nx=True → already exists
    result2 = await svc.record(rec)
    assert result2 is False


@pytest.mark.asyncio
async def test_burn_rate_calculation():
    from services.cost_intelligence.cost_analytics_service import CostAnalyticsService

    redis = AsyncMock()
    redis.hgetall = AsyncMock(return_value={b"usd_per_min": b"1.5"})
    db = AsyncMock()

    svc = CostAnalyticsService(redis, db)
    rate = await svc.get_burn_rate()

    assert rate["usd_per_min"] == pytest.approx(1.5)
    assert rate["usd_per_hour"] == pytest.approx(90.0)
    assert rate["projected_monthly"] == pytest.approx(90.0 * 24 * 30)


@pytest.mark.asyncio
async def test_anomaly_detection_triggers():
    from services.cost_intelligence.cost_analytics_service import (
        CostAnalyticsService, RequestCostRecord,
    )
    import math

    redis = AsyncMock()
    redis.set = AsyncMock(return_value=True)
    # Simulate baseline: ema=0.001, variance for std=0.0001
    ema = 0.001
    ema_sq = ema ** 2 + 0.0001 ** 2
    redis.hgetall = AsyncMock(return_value={
        b"ema": str(ema).encode(),
        b"ema_sq": str(ema_sq).encode(),
    })
    redis.hset = AsyncMock()
    redis.expire = AsyncMock()
    redis.pipeline = MagicMock(return_value=AsyncMock(
        __aenter__=AsyncMock(), __aexit__=AsyncMock(),
        zadd=AsyncMock(), zremrangebyscore=AsyncMock(), expire=AsyncMock(),
        execute=AsyncMock(return_value=[]),
    ))
    redis.zadd = AsyncMock()
    redis.zremrangebyscore = AsyncMock()
    redis.zrangebyscore = AsyncMock(return_value=[])

    db = AsyncMock()
    db.execute = AsyncMock()
    db.commit = AsyncMock()

    svc = CostAnalyticsService(redis, db)
    # Cost 100x above baseline → spike
    rec = RequestCostRecord(
        request_id="spike_001", org_id="org_a", user_id="u1",
        provider="openai", model="gpt-4", tier="premium",
        input_tokens=10000, output_tokens=5000,
        provider_cost_usd=1.0,  # >> ema=0.001
        billed_credits=5.0, credits_to_usd_rate=0.001,
        cache_hit=False, cache_tier="none",
        routing_downgrade=False, from_model=None,
    )
    # Just test _detect_anomaly doesn't raise
    await svc._detect_anomaly(rec)


# ─────────────────────────────────────────────────────────────
# Priority 2 – Beta Program
# ─────────────────────────────────────────────────────────────

def test_invite_token_roundtrip():
    from services.beta_program.beta_service import BetaProgramService, BetaCohort

    svc = BetaProgramService.__new__(BetaProgramService)
    token = svc.generate_invite_token("org_test", BetaCohort.WAVE_1, "admin@platform.io")
    assert isinstance(token, str)
    assert len(token) > 20

    payload = svc.verify_invite_token(token)
    assert payload is not None
    assert payload["org_id"] == "org_test"
    assert payload["cohort"] == BetaCohort.WAVE_1.value


def test_invite_token_tampered_rejected():
    from services.beta_program.beta_service import BetaProgramService, BetaCohort

    svc = BetaProgramService.__new__(BetaProgramService)
    token = svc.generate_invite_token("org_x", BetaCohort.WAVE_2, "admin")
    # Tamper
    bad = token[:-4] + "aaaa"
    assert svc.verify_invite_token(bad) is None


@pytest.mark.asyncio
async def test_beta_throttle():
    from services.beta_program.beta_service import BetaProgramService

    redis = AsyncMock()
    redis.incr = AsyncMock(return_value=1)
    redis.expire = AsyncMock()
    redis.get = AsyncMock(return_value=json.dumps({
        "throttle_rpm": "5", "status": "active",
        "feature_flags": "{}",
    }).encode())
    db = AsyncMock()
    db.execute = AsyncMock()

    svc = BetaProgramService(redis, db)
    # First request allowed
    allowed = await svc.check_throttle("org_beta")
    assert allowed is True

    # Over limit
    redis.incr = AsyncMock(return_value=100)
    allowed2 = await svc.check_throttle("org_beta")
    assert allowed2 is False


# ─────────────────────────────────────────────────────────────
# Priority 3 – Financial Jobs
# ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
@patch("workers.daily_financial_jobs.aioredis.from_url")
async def test_daily_jobs_idempotent(mock_from_url):
    """Second run for same date is a no-op."""
    from workers.daily_financial_jobs import DailyFinancialJobs

    redis = AsyncMock()
    redis.set = AsyncMock(return_value=None)  # Lock already acquired
    mock_from_url.return_value = redis
    http = AsyncMock()

    jobs = DailyFinancialJobs()
    jobs._redis = redis
    jobs._http = http

    await jobs.run_all("2026-01-01")
    # Should not call any DB methods
    http.post.assert_not_called()


# ─────────────────────────────────────────────────────────────
# Priority 4 – Provider Benchmarking
# ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_provider_scorecard_sla_compliance():
    from services.provider_benchmarking.provider_benchmarking_service import (
        ProviderBenchmarkingService,
    )
    from unittest.mock import AsyncMock, MagicMock

    redis = AsyncMock()
    db = AsyncMock()

    mock_row = MagicMock()
    mock_row.__getitem__ = lambda self, k: {
        "total": 1000,
        "avg_latency": 500.0,
        "p50": 400.0,
        "p95": 900.0,    # Within 3000ms SLA
        "p99": 1200.0,
        "success_rate": 0.998,
        "cost_per_1k": 0.5,
        "avg_quality": 0.85,
        "retry_rate": 0.01,
        "failover_rate": 0.005,
    }[k]

    result = MagicMock()
    result.mappings.return_value.one_or_none.return_value = mock_row
    db.execute = AsyncMock(return_value=result)

    svc = ProviderBenchmarkingService(redis, db)
    card = await svc.generate_scorecard("openai", "gpt-4o")

    assert card is not None
    assert card.p95_latency_ms == pytest.approx(900.0)
    assert card.sla_compliance is True
    assert 0 < card.composite_score <= 100


# ─────────────────────────────────────────────────────────────
# Priority 5 – SLO Management
# ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_slo_error_budget_calculation():
    from services.slo_management.slo_service import SLOManagementService, SLO_REGISTRY

    redis = AsyncMock()
    redis.setex = AsyncMock()
    redis.get = AsyncMock(return_value=None)
    db = AsyncMock()

    mock_row = MagicMock()
    mock_row.__getitem__ = lambda self, k: {"good_count": 9990, "total_count": 10000}[k]
    result = MagicMock()
    result.mappings.return_value.one_or_none.return_value = mock_row
    db.execute = AsyncMock(return_value=result)

    svc = SLOManagementService(redis, db)
    slo = SLO_REGISTRY[0]  # wallet_correctness, target 99.99%
    status = await svc.evaluate_slo(slo)

    assert status.current_pct == pytest.approx(99.9)
    assert status.sla_compliant is False  # 99.9 < 99.99
    assert status.error_budget_remaining_pct <= 0  # Budget exhausted


# ─────────────────────────────────────────────────────────────
# Priority 6 – Game-Day Scenarios
# ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_game_day_redis_outage():
    from chaos.game_day_runner import GameDayRunner

    runner = GameDayRunner()
    runner._redis = AsyncMock()
    runner._redis.set = AsyncMock(return_value=True)
    runner._http = AsyncMock()
    runner._http.get = AsyncMock(side_effect=Exception("connection refused"))
    runner._session_factory = None

    result = await runner._scenario_redis_outage("test_001")
    assert result.scenario == "redis_outage"
    assert isinstance(result.validation_checks, list)
    assert len(result.validation_checks) > 0


@pytest.mark.asyncio
async def test_game_day_cache_poisoning():
    from chaos.game_day_runner import GameDayRunner

    runner = GameDayRunner()
    runner._redis = AsyncMock()
    runner._redis.setex = AsyncMock()
    runner._redis.get = AsyncMock(return_value=json.dumps({"chaos": True, "result": "POISONED"}).encode())
    runner._redis.delete = AsyncMock()
    runner._http = AsyncMock()
    runner._session_factory = None

    result = await runner._scenario_cache_poisoning("test_002")
    assert result.scenario == "cache_poisoning"
    assert result.rollback_applied is True
    poison_check = next(c for c in result.validation_checks if c["check"] == "cache_poison_detected_by_schema")
    assert poison_check["passed"] is True


# ─────────────────────────────────────────────────────────────
# Priority 7 – Enterprise Ops
# ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_rbac_permission_check_owner():
    from services.enterprise_ops.enterprise_ops_service import EnterpriseOpsService, RBACRole

    redis = AsyncMock()
    redis.get = AsyncMock(return_value=json.dumps(["*"]).encode())
    db = AsyncMock()

    svc = EnterpriseOpsService(redis, db)
    assert await svc.check_permission("org_1", "owner_user", "billing:write") is True
    assert await svc.check_permission("org_1", "owner_user", "any_permission") is True


@pytest.mark.asyncio
async def test_rbac_permission_check_viewer_denied():
    from services.enterprise_ops.enterprise_ops_service import EnterpriseOpsService, RBACRole, ROLE_PERMISSIONS

    redis = AsyncMock()
    redis.get = AsyncMock(return_value=json.dumps(ROLE_PERMISSIONS[RBACRole.VIEWER]).encode())
    db = AsyncMock()

    svc = EnterpriseOpsService(redis, db)
    assert await svc.check_permission("org_1", "viewer_user", "billing:write") is False
    assert await svc.check_permission("org_1", "viewer_user", "org:read") is True


@pytest.mark.asyncio
async def test_usage_forecast_no_data():
    from services.enterprise_ops.enterprise_ops_service import EnterpriseOpsService

    redis = AsyncMock()
    db = AsyncMock()
    result_mock = MagicMock()
    result_mock.mappings.return_value.all.return_value = []
    db.execute = AsyncMock(return_value=result_mock)

    svc = EnterpriseOpsService(redis, db)
    forecast = await svc.forecast_monthly_spend("org_empty")
    assert forecast["forecast_usd"] == 0.0
    assert forecast["confidence"] == "low"
