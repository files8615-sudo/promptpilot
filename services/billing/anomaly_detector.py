import logging
import statistics
from typing import Optional

logger = logging.getLogger(__name__)

# A tenant is considered anomalous when its current hourly token burn
# is more than this multiple of its 7-day rolling baseline.
_ANOMALY_MULTIPLIER = 5

# Number of hourly buckets to keep per tenant in Redis (7 days × 24 hours).
_HISTORY_BUCKETS = 168

# TTL for a single hourly bucket key (slightly more than 1 hour to avoid
# races at the boundary).
_BUCKET_TTL_SECONDS = 3660


class TokenAnomalyDetector:
    """
    Detects abnormal token burn patterns per tenant.

    Strategy:
      1. Each request records the token count in a Redis hourly counter.
      2. A separate list key holds the last 168 hourly totals (7 days).
      3. ``is_anomalous()`` compares the current hour's burn against the
         7-day rolling average.  If it exceeds 5× the baseline the tenant
         is flagged so upstream callers can throttle, alert, or block.

    All Redis calls are best-effort.  A Redis outage degrades gracefully
    (anomaly check returns False) rather than blocking legitimate traffic.
    """

    def __init__(self, redis_client):
        self.redis = redis_client

    # ── Recording ──────────────────────────────────────────────────────────

    async def record_request(self, tenant_id: str, tokens: int) -> None:
        """
        Accumulate ``tokens`` into the current hourly bucket for this tenant.
        Also snapshots the completed hour into the rolling history list when
        the bucket key doesn't yet exist (i.e., at the start of a new hour).
        """
        if tokens <= 0:
            return

        hourly_key = f"token_burn:hourly:{tenant_id}"
        history_key = f"token_burn:history:{tenant_id}"

        try:
            pipe = self.redis.pipeline()
            pipe.incrby(hourly_key, tokens)
            pipe.expire(hourly_key, _BUCKET_TTL_SECONDS)
            results = await pipe.execute()
            current_hourly = results[0]

            # When the hourly counter was just created (== tokens because
            # INCRBY created the key), it means a new hour started.
            # Snapshot the previous hour's total into the rolling history.
            if current_hourly == tokens:
                await self._snapshot_hour(tenant_id, history_key)

        except Exception as exc:
            logger.warning(
                "TokenAnomalyDetector.record_request: Redis error for "
                "tenant=%s: %s",
                tenant_id, exc,
            )

    # ── Detection ──────────────────────────────────────────────────────────

    async def is_anomalous(self, tenant_id: str, current_tokens: int) -> bool:
        """
        Returns True when the current hourly token count is more than
        ``_ANOMALY_MULTIPLIER`` × the tenant's 7-day rolling average.

        Callers should treat a True result as a signal to throttle the
        tenant and raise an alert — not as a hard block by itself.
        """
        baseline = await self._get_7day_baseline(tenant_id)
        if baseline is None or baseline <= 0:
            # Not enough history to establish a baseline; allow the request.
            return False

        threshold = baseline * _ANOMALY_MULTIPLIER
        if current_tokens > threshold:
            logger.warning(
                "TOKEN ANOMALY DETECTED: tenant=%s current_hourly=%d "
                "baseline=%.2f threshold=%.2f multiplier=%dx",
                tenant_id, current_tokens, baseline, threshold,
                _ANOMALY_MULTIPLIER,
            )
            return True

        return False

    async def get_current_hourly_burn(self, tenant_id: str) -> int:
        """Return the token count accumulated in the current hour for a tenant."""
        hourly_key = f"token_burn:hourly:{tenant_id}"
        try:
            raw = await self.redis.get(hourly_key)
            return int(raw) if raw else 0
        except Exception as exc:
            logger.warning(
                "TokenAnomalyDetector.get_current_hourly_burn: Redis error "
                "for tenant=%s: %s",
                tenant_id, exc,
            )
            return 0

    # ── Private helpers ────────────────────────────────────────────────────

    async def _get_7day_baseline(self, tenant_id: str) -> Optional[float]:
        """
        Compute the mean hourly token burn over the last 7 days (168 buckets).
        Returns None if fewer than 24 hourly samples are available.
        """
        history_key = f"token_burn:history:{tenant_id}"
        try:
            raw_list = await self.redis.lrange(history_key, 0, _HISTORY_BUCKETS - 1)
            if not raw_list or len(raw_list) < 24:
                return None

            values = [
                int(v.decode() if isinstance(v, bytes) else v)
                for v in raw_list
            ]
            return statistics.mean(values)
        except Exception as exc:
            logger.warning(
                "TokenAnomalyDetector._get_7day_baseline: Redis error for "
                "tenant=%s: %s",
                tenant_id, exc,
            )
            return None

    async def _snapshot_hour(self, tenant_id: str, history_key: str) -> None:
        """
        Read the previous hourly total (before the new bucket was created)
        and push it onto the history list.  Trims the list to 168 entries.
        """
        # At the start of a new hour the previous bucket key still exists
        # for up to _BUCKET_TTL_SECONDS.  We read *and* snapshot it before
        # it expires.
        prev_hourly_key = f"token_burn:hourly:{tenant_id}"
        try:
            raw = await self.redis.get(prev_hourly_key)
            prev_total = int(raw.decode() if isinstance(raw, bytes) else raw) if raw else 0

            pipe = self.redis.pipeline()
            pipe.lpush(history_key, str(prev_total))
            pipe.ltrim(history_key, 0, _HISTORY_BUCKETS - 1)
            # History list never needs expiry — it self-trims to 168 entries.
            await pipe.execute()
        except Exception as exc:
            logger.warning(
                "TokenAnomalyDetector._snapshot_hour: Redis error for "
                "tenant=%s: %s",
                tenant_id, exc,
            )
