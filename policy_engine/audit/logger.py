"""
PolicyAuditLogger: Immutable audit trail for all policy evaluation events.
Writes to Redis Streams for guaranteed ordering and replay capability.
Falls back to structured logging if Redis is unavailable.
"""
import json
import logging
import time
import uuid
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_MAX_AUDIT_STREAM_LENGTH = 100_000  # Trim Redis stream to last 100k events


class PolicyAuditEvent:
    """Represents a single immutable policy evaluation audit record."""

    def __init__(
        self,
        policy_id: str,
        version: str,
        context_hash: str,
        outcome: bool,
        reasons: List[str],
        duration_ms: float,
        tenant_id: Optional[str] = None,
        trace_id: Optional[str] = None,
    ):
        self.event_id = str(uuid.uuid4())
        self.policy_id = policy_id
        self.version = version
        self.context_hash = context_hash
        self.outcome = outcome
        self.reasons = reasons
        self.duration_ms = duration_ms
        self.tenant_id = tenant_id
        self.trace_id = trace_id
        self.timestamp = time.time()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "policy_id": self.policy_id,
            "version": self.version,
            "context_hash": self.context_hash,
            "outcome": "allowed" if self.outcome else "denied",
            "reasons": self.reasons,
            "duration_ms": round(self.duration_ms, 3),
            "tenant_id": self.tenant_id,
            "trace_id": self.trace_id,
            "timestamp": self.timestamp,
        }


class PolicyAuditLogger:
    """
    Writes policy evaluation events to Redis Streams for guaranteed ordering.

    Stream key per policy:  ``policy:audit:{policy_id}``
    Global stream (all):    ``policy:audit:all``

    If Redis is not available, events are written as structured log lines.
    """

    def __init__(self, redis_client=None):
        self._redis = redis_client

    async def log(self, event: PolicyAuditEvent) -> Optional[str]:
        """
        Append an audit event to Redis Streams.
        Returns the Redis Stream entry ID on success, None on fallback.
        """
        event_dict = event.to_dict()

        if self._redis is not None:
            try:
                stream_key = f"policy:audit:{event.policy_id}"
                global_key = "policy:audit:all"

                # Redis Streams require string values
                fields = {
                    k: json.dumps(v) if isinstance(v, (list, dict)) else str(v)
                    for k, v in event_dict.items()
                }

                entry_id = await self._redis.xadd(
                    stream_key, fields,
                    maxlen=_MAX_AUDIT_STREAM_LENGTH, approximate=True,
                )
                await self._redis.xadd(
                    global_key, {**fields, "_stream": stream_key},
                    maxlen=_MAX_AUDIT_STREAM_LENGTH, approximate=True,
                )
                return entry_id
            except Exception as exc:
                logger.error(f"Failed to write audit event to Redis Stream: {exc}")

        # Fallback: structured log output
        outcome_str = "ALLOWED" if event.outcome else "DENIED"
        logger.info(
            "POLICY_AUDIT "
            f"policy_id={event.policy_id} "
            f"outcome={outcome_str} "
            f"duration_ms={event.duration_ms:.2f} "
            f"tenant={event.tenant_id} "
            f"trace={event.trace_id}"
        )
        return None

    async def read_audit_trail(self, policy_id: str, count: int = 100) -> List[Dict]:
        """Read the last N audit events for a specific policy from Redis Streams."""
        if self._redis is None:
            return []
        try:
            stream_key = f"policy:audit:{policy_id}"
            entries = await self._redis.xrevrange(stream_key, count=count)
            result = []
            for _, entry in entries:
                deserialized = {}
                for k, v in entry.items():
                    try:
                        deserialized[k] = json.loads(v) if v.startswith(("[", "{")) else v
                    except (json.JSONDecodeError, AttributeError):
                        deserialized[k] = v
                result.append(deserialized)
            return result
        except Exception as exc:
            logger.error(f"Failed to read audit trail for {policy_id}: {exc}")
            return []
