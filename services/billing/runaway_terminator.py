import logging
from typing import Optional

logger = logging.getLogger(__name__)

# Default block duration in seconds (1 hour). Overridable per call.
_DEFAULT_BLOCK_SECONDS = 3600


class RunawaySessionTerminator:
    """
    Immediately kills runaway workflows or API sessions that exceed
    token or cost thresholds to prevent financial damage.

    Sets an emergency block key in Redis that all routing middleware
    checks before forwarding any request.  The block is lifted either
    by an operator calling lift_termination() or by TTL expiry.
    """

    def __init__(self, redis_client, event_bus):
        self.redis = redis_client
        self.bus = event_bus

    async def terminate_session(
        self,
        tenant_id: str,
        org_id: str,
        reason: str,
        block_seconds: int = _DEFAULT_BLOCK_SECONDS,
    ) -> None:
        """
        Hard-stops all inflight requests for an org by setting an emergency
        block key in Redis.  All routing middleware checks this key before
        dispatching any LLM call.

        Args:
            tenant_id:     Tenant owning the org.
            org_id:        Organisation to block.
            reason:        Human-readable reason stored in the Redis value
                           (visible in admin dashboards).
            block_seconds: How long the block lasts before auto-expiry.
                           Defaults to 3600 (1 hour).
        """
        block_key = f"emergency_block:org:{org_id}"
        try:
            await self.redis.set(block_key, reason, ex=block_seconds)
            logger.critical(
                "RUNAWAY TERMINATION ACTIVATED: org=%s tenant=%s reason=%s "
                "block_duration_s=%d",
                org_id, tenant_id, reason, block_seconds,
            )
        except Exception as exc:
            # Redis failure must never silence the critical log.
            logger.critical(
                "RUNAWAY TERMINATION FAILED to set Redis block for org=%s: %s — "
                "manual intervention required!",
                org_id, exc,
            )

        # Publish event to the internal event bus so downstream consumers
        # (alerting, WebSocket broadcaster, Slack/PagerDuty) can react.
        try:
            await self.bus.publish(
                "billing.runaway_terminated",
                {
                    "org_id": org_id,
                    "tenant_id": tenant_id,
                    "reason": reason,
                    "block_seconds": block_seconds,
                },
            )
        except Exception as exc:
            logger.warning(
                "RunawayTerminator: event bus publish failed for org=%s: %s",
                org_id, exc,
            )

    async def is_blocked(self, org_id: str) -> bool:
        """
        Returns True if the org currently has an active emergency block.
        Call this from request routing middleware before dispatching.
        """
        block_key = f"emergency_block:org:{org_id}"
        try:
            value = await self.redis.get(block_key)
            return value is not None
        except Exception as exc:
            # On Redis failure, fail open (don't block legitimate traffic).
            logger.warning(
                "RunawayTerminator.is_blocked: Redis unavailable for org=%s, "
                "failing open: %s",
                org_id, exc,
            )
            return False

    async def get_block_reason(self, org_id: str) -> Optional[str]:
        """Return the reason string for an active block, or None if not blocked."""
        block_key = f"emergency_block:org:{org_id}"
        try:
            raw = await self.redis.get(block_key)
            if raw is None:
                return None
            return raw.decode() if isinstance(raw, bytes) else str(raw)
        except Exception:
            return None

    async def lift_termination(self, org_id: str, operator: str) -> None:
        """
        Removes the emergency block for an org.  Should only be called
        after root-cause analysis and explicit operator approval.

        Args:
            org_id:    Organisation to unblock.
            operator:  Identity of the operator authorising the lift
                       (stored in the audit log).
        """
        block_key = f"emergency_block:org:{org_id}"
        try:
            await self.redis.delete(block_key)
            logger.info(
                "Runaway termination lifted: org=%s by_operator=%s",
                org_id, operator,
            )
        except Exception as exc:
            logger.error(
                "RunawayTerminator: failed to lift block for org=%s: %s",
                org_id, exc,
            )

        # Publish lift event so downstream systems re-enable the org.
        try:
            await self.bus.publish(
                "billing.runaway_lifted",
                {"org_id": org_id, "lifted_by": operator},
            )
        except Exception as exc:
            logger.warning(
                "RunawayTerminator: event bus publish (lift) failed for org=%s: %s",
                org_id, exc,
            )
