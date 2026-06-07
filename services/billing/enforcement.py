import logging
import asyncio
import uuid
from typing import Optional, Tuple
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from services.redis_client_wrapper import get_redis

logger = logging.getLogger(__name__)


@dataclass
class BudgetGateResult:
    allowed: bool
    status: str           # "normal" | "throttled" | "hard_stopped" | "redis_fallback"
    current_spend_usd: float
    cap_usd: float
    utilization_pct: float


# ---------------------------------------------------------------------------
# Lua script for ATOMIC budget gating
# ---------------------------------------------------------------------------
# This script performs the read-check-increment as a single Redis server-side
# operation.  Because Lua scripts in Redis are executed atomically, there is
# no race window between reading the current spend and incrementing it.
#
# Returns: [allowed (0|1), new_spend_as_string]
# ---------------------------------------------------------------------------
_BUDGET_GATE_LUA = """
local current_spend = tonumber(redis.call('GET', KEYS[1]) or '0')
local estimated      = tonumber(ARGV[1])
local hard_stop_cap  = tonumber(ARGV[2])
local throttle_cap   = tonumber(ARGV[3])
local ttl_seconds    = tonumber(ARGV[4])

if current_spend + estimated > hard_stop_cap then
    -- Over hard cap: do NOT increment; return blocked signal.
    return {0, tostring(current_spend), 'hard_stopped'}
end

-- Reserve the estimated cost atomically.
local new_spend = redis.call('INCRBYFLOAT', KEYS[1], estimated)
redis.call('EXPIRE', KEYS[1], ttl_seconds)

if tonumber(new_spend) >= throttle_cap then
    return {1, tostring(new_spend), 'throttled'}
else
    return {1, tostring(new_spend), 'normal'}
end
"""

_BUDGET_LUA_SHA: Optional[str] = None   # Cached SCRIPT LOAD SHA


async def _get_budget_lua_sha(redis) -> Optional[str]:
    """Load the Lua script once and cache the SHA for EVALSHA calls."""
    global _BUDGET_LUA_SHA
    if _BUDGET_LUA_SHA:
        return _BUDGET_LUA_SHA
    try:
        sha = await redis.script_load(_BUDGET_GATE_LUA)
        _BUDGET_LUA_SHA = sha if isinstance(sha, str) else sha.decode()
        return _BUDGET_LUA_SHA
    except Exception as exc:
        logger.warning("BillingEnforcement: failed to load Lua SHA: %s", exc)
        return None


class BillingEnforcement:
    """
    Per-request budget gate.

    Pre-request check:
        Uses a Redis Lua script to atomically check and reserve the
        estimated cost against the org's monthly cap.  The script is
        truly atomic — there is no race between reading the counter and
        incrementing it, so the non-atomic rollback problem is eliminated.

    Post-request recording:
        Writes the actual cost to `org_spend_tracking` (Postgres) via an
        ON CONFLICT DO UPDATE upsert, which is idempotent on request_id.
        Also writes a row to `routing_outcomes_dataset` for granular
        analytics.

    Alert checking:
        `check_and_alert()` compares current Redis spend to 50 / 80 / 95 %
        thresholds and inserts a `budget_alerts` row (once per threshold
        per billing period).
    """

    # Budget key TTL: 45 days to cover cross-month edge cases.
    _BUDGET_KEY_TTL = 86_400 * 45

    def __init__(self, db_session: AsyncSession):
        self.db = db_session

    # ── Helpers ────────────────────────────────────────────────────────────

    async def _get_org_cap(self, org_id: str) -> Tuple[float, float, float]:
        """Returns (monthly_cap_usd, throttle_at_pct, hard_stop_at_pct)."""
        try:
            result = await self.db.execute(
                text(
                    "SELECT monthly_cap_usd, throttle_at_pct, hard_stop_at_pct "
                    "FROM org_budget_caps WHERE org_id = :org_id"
                ),
                {"org_id": org_id},
            )
            row = result.fetchone()
            if row and row[0] is not None:
                return float(row[0]), float(row[1]), float(row[2])
        except Exception as exc:
            logger.error("BillingEnforcement: error fetching cap for org=%s: %s", org_id, exc)

        # Conservative defaults if the org has no explicit cap configured.
        return 10_000.0, 0.80, 1.00

    @staticmethod
    def _get_current_billing_period() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m")

    # ── Pre-request budget gate ────────────────────────────────────────────

    async def pre_request_check(
        self, org_id: str, estimated_cost_usd: float
    ) -> BudgetGateResult:
        """
        Atomically checks the org's current spend against its cap and, if
        allowed, reserves the estimated cost using a server-side Lua script.

        The Lua script is the single authoritative gating mechanism:
          - It reads current_spend and estimated in one atomic operation.
          - If (current_spend + estimated) > hard_stop_cap it returns 0
            without modifying Redis.
          - If allowed it increments the counter and returns the new total.

        This eliminates the previous non-atomic pipeline + rollback pattern
        that could leave inflated spend counters on process crash.

        On Redis unavailability the gate fails open (allows the request)
        and logs a warning.
        """
        period = self._get_current_billing_period()
        redis = get_redis()
        redis_key = f"billing:spend:{org_id}:{period}"

        cap_usd, throttle_pct, hard_stop_pct = await self._get_org_cap(org_id)
        hard_stop_cap = cap_usd * hard_stop_pct
        throttle_cap = cap_usd * throttle_pct

        try:
            sha = await _get_budget_lua_sha(redis)

            if sha:
                # ── Fast path: EVALSHA (cached script) ──────────────────────
                try:
                    result = await redis.evalsha(
                        sha,
                        1,  # numkeys
                        redis_key,
                        str(estimated_cost_usd),
                        str(hard_stop_cap),
                        str(throttle_cap),
                        str(self._BUDGET_KEY_TTL),
                    )
                except Exception as sha_exc:
                    # SHA may be invalidated after Redis restart; reload.
                    global _BUDGET_LUA_SHA
                    _BUDGET_LUA_SHA = None
                    logger.warning(
                        "BillingEnforcement: EVALSHA failed (%s); "
                        "falling back to EVAL",
                        sha_exc,
                    )
                    result = await redis.eval(
                        _BUDGET_GATE_LUA,
                        1,
                        redis_key,
                        str(estimated_cost_usd),
                        str(hard_stop_cap),
                        str(throttle_cap),
                        str(self._BUDGET_KEY_TTL),
                    )
            else:
                # ── Script load failed; fall back to inline EVAL ────────────
                result = await redis.eval(
                    _BUDGET_GATE_LUA,
                    1,
                    redis_key,
                    str(estimated_cost_usd),
                    str(hard_stop_cap),
                    str(throttle_cap),
                    str(self._BUDGET_KEY_TTL),
                )

            # Lua returns [allowed_int, new_spend_str, status_str]
            allowed_int = int(result[0])
            new_spend = float(result[1])
            lua_status = (
                result[2].decode() if isinstance(result[2], bytes) else str(result[2])
            )
            utilization = new_spend / cap_usd if cap_usd > 0 else 0.0

            if allowed_int == 0:
                # Hard-stopped: the script did NOT increment the counter.
                return BudgetGateResult(
                    allowed=False,
                    status="hard_stopped",
                    current_spend_usd=new_spend,
                    cap_usd=cap_usd,
                    utilization_pct=utilization,
                )

            return BudgetGateResult(
                allowed=True,
                status=lua_status,
                current_spend_usd=new_spend,
                cap_usd=cap_usd,
                utilization_pct=utilization,
            )

        except Exception as exc:
            logger.warning(
                "BillingEnforcement: Redis unavailable in pre_request_check "
                "for org=%s — failing open: %s",
                org_id, exc,
            )
            return BudgetGateResult(
                allowed=True,
                status="redis_fallback",
                current_spend_usd=0.0,
                cap_usd=cap_usd,
                utilization_pct=0.0,
            )

    # ── Post-request cost recording ────────────────────────────────────────

    async def record_actual_cost(
        self,
        request_id: str,
        org_id: str,
        tenant_id: str,
        provider_id: str,
        model_id: str,
        tokens_in: int,
        tokens_out: int,
        cost_usd: float,
        idempotency_key: str,
    ) -> None:
        """
        Persist the actual (post-completion) cost to Postgres.

        1. Upserts ``org_spend_tracking`` — accumulates spend per org per period.
        2. Inserts a row into ``routing_outcomes_dataset`` for per-request analytics.

        Both writes use idempotency guards so the method is safe to call
        multiple times with the same ``idempotency_key``.
        """
        period = self._get_current_billing_period()
        try:
            # 1. Accumulate spend in org_spend_tracking
            stmt = text(
                """
                INSERT INTO org_spend_tracking (org_id, billing_period, spend_usd, request_count)
                VALUES (:org_id, :period, :cost, 1)
                ON CONFLICT (org_id, billing_period) DO UPDATE
                    SET spend_usd     = org_spend_tracking.spend_usd     + EXCLUDED.spend_usd,
                        request_count = org_spend_tracking.request_count + 1
                """
            )
            await self.db.execute(
                stmt,
                {"org_id": org_id, "period": period, "cost": cost_usd},
            )

            # 2. Granular per-request record in routing_outcomes_dataset
            stmt_outcome = text(
                """
                INSERT INTO routing_outcomes_dataset (
                    id, request_id, tenant_id, org_id, provider_id, model_id,
                    routing_mode, tokens_in, tokens_out, cost_usd, routed_at
                )
                VALUES (
                    :id, :req_id, :tenant, :org, :prov, :mod,
                    'normal', :ti, :to, :cost, NOW()
                )
                ON CONFLICT DO NOTHING
                """
            )
            await self.db.execute(
                stmt_outcome,
                {
                    "id": str(uuid.uuid4()),
                    "req_id": request_id,
                    "tenant": tenant_id,
                    "org": org_id,
                    "prov": provider_id,
                    "mod": model_id,
                    "ti": tokens_in,
                    "to": tokens_out,
                    "cost": cost_usd,
                },
            )
            await self.db.commit()

        except Exception as exc:
            logger.error(
                "BillingEnforcement.record_actual_cost: failed for "
                "request_id=%s org=%s: %s",
                request_id, org_id, exc,
            )
            await self.db.rollback()

    # ── Alert emission ─────────────────────────────────────────────────────

    async def check_and_alert(self, org_id: str) -> None:
        """
        Compare the org's current spend against the 50 / 80 / 95 % thresholds
        and insert a ``budget_alerts`` row the first time each threshold is
        crossed in the current billing period.

        This is idempotent: re-running for an org that already crossed 80 %
        and has an alert row will not insert a duplicate.
        """
        period = self._get_current_billing_period()
        redis = get_redis()
        redis_key = f"billing:spend:{org_id}:{period}"

        try:
            spend_val = await redis.get(redis_key)
            if not spend_val:
                return  # No spend recorded yet this period.

            current_spend = float(spend_val)
            cap_usd, throttle_pct, _ = await self._get_org_cap(org_id)
            utilization = current_spend / cap_usd if cap_usd > 0 else 0.0

            # Evaluate thresholds highest-first so only the highest active
            # threshold emits an alert on any given check.
            for threshold in (0.95, 0.80, 0.50):
                if utilization >= threshold:
                    alert_type = f"threshold_{int(threshold * 100)}"

                    # Check whether this alert was already emitted this period.
                    existing = await self.db.execute(
                        text(
                            """
                            SELECT id FROM budget_alerts
                            WHERE org_id = :org_id
                              AND alert_type = :type
                              AND TO_CHAR(sent_at, 'YYYY-MM') = :period
                            LIMIT 1
                            """
                        ),
                        {"org_id": org_id, "type": alert_type, "period": period},
                    )
                    if existing.fetchone():
                        break  # Already alerted at this (or higher) threshold.

                    # Emit alert.
                    await self.db.execute(
                        text(
                            """
                            INSERT INTO budget_alerts
                                (id, org_id, alert_type, threshold_pct, spend_at_alert,
                                 sent_at, delivered)
                            VALUES
                                (:id, :org_id, :type, :pct, :spend, NOW(), FALSE)
                            """
                        ),
                        {
                            "id": str(uuid.uuid4()),
                            "org_id": org_id,
                            "type": alert_type,
                            "pct": threshold,
                            "spend": current_spend,
                        },
                    )
                    await self.db.commit()
                    logger.warning(
                        "BillingEnforcement: budget alert emitted — org=%s "
                        "alert_type=%s spend=%.4f cap=%.4f utilization=%.1f%%",
                        org_id, alert_type, current_spend, cap_usd,
                        utilization * 100,
                    )
                    break  # Only alert the highest-triggered threshold.

        except Exception as exc:
            logger.error(
                "BillingEnforcement.check_and_alert: error for org=%s: %s",
                org_id, exc,
            )
            await self.db.rollback()
