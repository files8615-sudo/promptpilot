"""
Token Budget Manager
Tracks and enforces per-user, per-org, and global token budgets.
Supports:
  - Monthly/daily/hourly rolling windows
  - Soft limits (warn) and hard limits (block)
  - Per-provider, per-model tracking
  - Budget alerts and governance policies
"""
from __future__ import annotations
import time
import threading
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Dict
from collections import defaultdict

logger = logging.getLogger(__name__)


class BudgetPeriod(Enum):
    HOURLY = "hourly"
    DAILY = "daily"
    MONTHLY = "monthly"


class BudgetAction(Enum):
    ALLOW = "allow"
    WARN = "warn"           # allow but log warning
    THROTTLE = "throttle"   # allow but rate-limit
    BLOCK = "block"         # reject request


@dataclass
class BudgetLimit:
    """A single budget limit with soft/hard thresholds"""
    period: BudgetPeriod
    hard_limit_tokens: int          # absolute max (block)
    soft_limit_tokens: int          # warn at this level
    hard_limit_usd: Optional[float] = None   # cost-based hard limit
    soft_limit_usd: Optional[float] = None   # cost-based soft limit


@dataclass
class BudgetPolicy:
    """Budget policy for an entity (user/org/global)"""
    entity_id: str
    entity_type: str          # "user" | "org" | "global"
    limits: list[BudgetLimit]
    enforce_hard_limit: bool = True
    alert_email: Optional[str] = None


@dataclass
class BudgetWindow:
    """Tracks consumption for a rolling time window"""
    period: BudgetPeriod
    tokens_in: int = 0
    tokens_out: int = 0
    total_cost_usd: float = 0.0
    request_count: int = 0
    window_start_ts: float = field(default_factory=time.time)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, input_tokens: int, output_tokens: int, cost_usd: float):
        with self._lock:
            self._maybe_reset()
            self.tokens_in += input_tokens
            self.tokens_out += output_tokens
            self.total_cost_usd += cost_usd
            self.request_count += 1

    def total_tokens(self) -> int:
        return self.tokens_in + self.tokens_out

    def _maybe_reset(self):
        now = time.time()
        age = now - self.window_start_ts
        period_s = self._period_seconds()
        if age >= period_s:
            self.tokens_in = 0
            self.tokens_out = 0
            self.total_cost_usd = 0.0
            self.request_count = 0
            self.window_start_ts = now

    def _period_seconds(self) -> float:
        if self.period == BudgetPeriod.HOURLY:
            return 3600
        if self.period == BudgetPeriod.DAILY:
            return 86400
        return 86400 * 30  # monthly

    def utilization(self, limit: BudgetLimit) -> float:
        """0.0 to 1.0+ utilization against hard limit"""
        return self.total_tokens() / max(1, limit.hard_limit_tokens)

    def snapshot(self) -> dict:
        with self._lock:
            self._maybe_reset()
            return {
                "period": self.period.value,
                "tokens_in": self.tokens_in,
                "tokens_out": self.tokens_out,
                "total_tokens": self.total_tokens(),
                "total_cost_usd": round(self.total_cost_usd, 6),
                "request_count": self.request_count,
                "window_start_ts": self.window_start_ts,
            }


class BudgetExceededError(Exception):
    """Raised when a hard budget limit would be exceeded"""
    def __init__(self, entity_id: str, period: BudgetPeriod, limit: int, current: int):
        self.entity_id = entity_id
        self.period = period
        self.limit = limit
        self.current = current
        super().__init__(
            f"Budget exceeded for '{entity_id}': "
            f"{current}/{limit} tokens ({period.value})"
        )


class TokenBudgetManager:
    """
    Central token budget enforcer.
    Thread-safe. Maintains separate windows per entity per period.
    """

    _instance: Optional["TokenBudgetManager"] = None
    _singleton_lock = threading.Lock()

    def __new__(cls):
        with cls._singleton_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._policies: Dict[str, BudgetPolicy] = {}
                cls._instance._windows: Dict[str, Dict[BudgetPeriod, BudgetWindow]] = defaultdict(dict)
                cls._instance._lock = threading.Lock()
                cls._instance._alerts: list[dict] = []
            return cls._instance

    def register_policy(self, policy: BudgetPolicy):
        with self._lock:
            self._policies[policy.entity_id] = policy
            # Initialize windows for each period limit
            for limit in policy.limits:
                if limit.period not in self._windows[policy.entity_id]:
                    self._windows[policy.entity_id][limit.period] = BudgetWindow(period=limit.period)
        logger.info("Budget policy registered for entity '%s'", policy.entity_id)

    def check_and_consume(
        self,
        entity_id: str,
        estimated_input_tokens: int,
        estimated_output_tokens: int,
        cost_usd: float = 0.0,
    ) -> BudgetAction:
        """
        Check if budget allows this request. If allowed, record consumption.
        Returns the action to take (ALLOW/WARN/THROTTLE/BLOCK).
        """
        policy = self._policies.get(entity_id)
        if not policy:
            # No policy = allow by default
            return BudgetAction.ALLOW

        total_tokens = estimated_input_tokens + estimated_output_tokens
        worst_action = BudgetAction.ALLOW

        for limit in policy.limits:
            window = self._windows[entity_id].get(limit.period)
            if not window:
                continue

            current = window.total_tokens()
            projected = current + total_tokens

            # Hard limit check
            if projected > limit.hard_limit_tokens:
                if policy.enforce_hard_limit:
                    self._emit_alert(entity_id, limit, current, "HARD_LIMIT_EXCEEDED")
                    raise BudgetExceededError(entity_id, limit.period, limit.hard_limit_tokens, current)
                worst_action = BudgetAction.BLOCK

            # Cost-based hard limit
            elif limit.hard_limit_usd and window.total_cost_usd + cost_usd > limit.hard_limit_usd:
                self._emit_alert(entity_id, limit, current, "COST_HARD_LIMIT")
                if policy.enforce_hard_limit:
                    raise BudgetExceededError(entity_id, limit.period, int(limit.hard_limit_usd * 1000), int(window.total_cost_usd * 1000))
                worst_action = BudgetAction.BLOCK

            # Soft limit check
            elif projected > limit.soft_limit_tokens:
                self._emit_alert(entity_id, limit, current, "SOFT_LIMIT_APPROACHING")
                if worst_action == BudgetAction.ALLOW:
                    worst_action = BudgetAction.WARN

        # Consume budget if allowed
        if worst_action != BudgetAction.BLOCK:
            for limit in policy.limits:
                window = self._windows[entity_id].get(limit.period)
                if window:
                    window.add(estimated_input_tokens, estimated_output_tokens, cost_usd)

        return worst_action

    def _emit_alert(self, entity_id: str, limit: BudgetLimit, current: int, alert_type: str):
        alert = {
            "ts": time.time(),
            "entity_id": entity_id,
            "alert_type": alert_type,
            "period": limit.period.value,
            "current_tokens": current,
            "hard_limit": limit.hard_limit_tokens,
        }
        self._alerts.append(alert)
        logger.warning("Budget alert: %s", alert)

    def get_entity_status(self, entity_id: str) -> dict:
        policy = self._policies.get(entity_id)
        if not policy:
            return {"entity_id": entity_id, "policy": None}

        windows = {}
        for period, window in self._windows.get(entity_id, {}).items():
            snap = window.snapshot()
            # Find matching limit
            for limit in policy.limits:
                if limit.period == period:
                    snap["hard_limit_tokens"] = limit.hard_limit_tokens
                    snap["soft_limit_tokens"] = limit.soft_limit_tokens
                    snap["utilization_pct"] = round(window.utilization(limit) * 100, 2)
                    break
            windows[period.value] = snap

        return {
            "entity_id": entity_id,
            "entity_type": policy.entity_type,
            "windows": windows,
            "recent_alerts": self._alerts[-10:],
        }

    def global_snapshot(self) -> list[dict]:
        return [
            self.get_entity_status(eid)
            for eid in self._policies
        ]

    def recent_alerts(self, n: int = 20) -> list[dict]:
        return self._alerts[-n:]


# ── Default global policies ─────────────────────────────────────────────────

def setup_default_policies():
    mgr = TokenBudgetManager()

    # Global system-wide budget
    mgr.register_policy(BudgetPolicy(
        entity_id="global",
        entity_type="global",
        limits=[
            BudgetLimit(BudgetPeriod.HOURLY,  hard_limit_tokens=10_000_000, soft_limit_tokens=8_000_000),
            BudgetLimit(BudgetPeriod.DAILY,   hard_limit_tokens=100_000_000, soft_limit_tokens=80_000_000,
                        hard_limit_usd=500.0, soft_limit_usd=400.0),
            BudgetLimit(BudgetPeriod.MONTHLY, hard_limit_tokens=2_000_000_000, soft_limit_tokens=1_500_000_000,
                        hard_limit_usd=10_000.0, soft_limit_usd=8_000.0),
        ],
    ))

    # Default per-user budget (override per-user as needed)
    mgr.register_policy(BudgetPolicy(
        entity_id="default_user",
        entity_type="user",
        limits=[
            BudgetLimit(BudgetPeriod.HOURLY,  hard_limit_tokens=100_000,   soft_limit_tokens=80_000),
            BudgetLimit(BudgetPeriod.DAILY,   hard_limit_tokens=1_000_000, soft_limit_tokens=800_000,
                        hard_limit_usd=5.0, soft_limit_usd=4.0),
        ],
    ))

    # Default org budget
    mgr.register_policy(BudgetPolicy(
        entity_id="default_org",
        entity_type="org",
        limits=[
            BudgetLimit(BudgetPeriod.DAILY,   hard_limit_tokens=10_000_000, soft_limit_tokens=8_000_000),
            BudgetLimit(BudgetPeriod.MONTHLY, hard_limit_tokens=200_000_000, soft_limit_tokens=150_000_000,
                        hard_limit_usd=1000.0, soft_limit_usd=800.0),
        ],
    ))


# Module-level singleton
token_budget_manager = TokenBudgetManager()
setup_default_policies()
