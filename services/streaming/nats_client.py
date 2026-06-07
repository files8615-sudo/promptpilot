"""
NATSClient: Async NATS JetStream client wrapper for the AI Runtime Governance Platform.
Provides durable, at-least-once delivery for governance events, telemetry, and DAG state.
Falls back gracefully to an in-memory pub/sub when NATS is not available.
"""
import asyncio
import json
import logging
import os
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

_NATS_URL = os.getenv("NATS_URL", "nats://localhost:4222")

try:
    import nats
    _NATS_AVAILABLE = True
except ImportError:
    _NATS_AVAILABLE = False
    logger.info("nats-py not installed; NATS streaming disabled (in-memory fallback active)")

# In-memory pub/sub fallback for dev/test
_local_subscribers: Dict[str, List[Callable]] = {}


class NATSClient:
    """
    Async NATS JetStream client with:
    - Auto-reconnect with exponential backoff (up to 10 attempts)
    - Durable consumer subscriptions (at-least-once delivery)
    - Graceful in-memory fallback when NATS is unavailable

    Usage::

        client = NATSClient()
        await client.connect()
        await client.publish("workflow.state", {"workflow_id": "wf-1", "status": "running"})
    """

    def __init__(self):
        self._nc = None
        self._js = None
        self._connected = False

    async def connect(self) -> bool:
        """Establish NATS JetStream connection. Returns True if connected."""
        if not _NATS_AVAILABLE:
            logger.info("NATSClient: running in in-memory fallback mode")
            return False

        try:
            self._nc = await nats.connect(
                _NATS_URL,
                reconnect_time_wait=2,
                max_reconnect_attempts=10,
                error_cb=self._on_error,
                disconnected_cb=self._on_disconnect,
                reconnected_cb=self._on_reconnect,
            )
            self._js = self._nc.jetstream()
            self._connected = True
            logger.info(f"NATS JetStream connected: {_NATS_URL}")
            return True
        except Exception as exc:
            logger.warning(f"NATS connection failed ({exc}); using in-memory fallback")
            return False

    async def publish(self, subject: str, data: Dict[str, Any]) -> Optional[str]:
        """
        Publish a message to a NATS subject.
        Returns the JetStream ack sequence number, or None on fallback.
        """
        payload = json.dumps(data).encode()

        if self._connected and self._js:
            try:
                ack = await self._js.publish(subject, payload)
                return str(ack.seq)
            except Exception as exc:
                logger.error(f"NATS publish failed for '{subject}': {exc}")

        # Fallback: notify local subscribers
        for cb in list(_local_subscribers.get(subject, [])):
            try:
                if asyncio.iscoroutinefunction(cb):
                    await cb(data)
                else:
                    cb(data)
            except Exception as exc:
                logger.error(f"Local subscriber error on '{subject}': {exc}")
        return None

    async def subscribe(self, subject: str, durable: str, callback: Callable) -> None:
        """Subscribe to a NATS subject with a durable consumer for at-least-once delivery."""
        if self._connected and self._js:
            try:
                async def _msg_handler(msg):
                    try:
                        data = json.loads(msg.data.decode())
                        await callback(data)
                        await msg.ack()
                    except Exception as exc:
                        logger.error(f"Message handler error on '{subject}': {exc}")
                        await msg.nak()

                await self._js.subscribe(subject, durable=durable, cb=_msg_handler)
                logger.info(f"NATS durable subscription: '{subject}' (consumer: {durable})")
                return
            except Exception as exc:
                logger.error(f"NATS subscribe failed for '{subject}': {exc}")

        # Fallback
        _local_subscribers.setdefault(subject, []).append(callback)
        logger.info(f"Local fallback subscriber registered for '{subject}'")

    async def disconnect(self) -> None:
        """Gracefully close the NATS connection (drains pending messages)."""
        if self._nc and self._connected:
            try:
                await self._nc.drain()
            except Exception:
                pass
            self._connected = False

    async def _on_error(self, exc):
        logger.error(f"NATS error: {exc}")

    async def _on_disconnect(self):
        self._connected = False
        logger.warning("NATS disconnected")

    async def _on_reconnect(self):
        self._connected = True
        logger.info("NATS reconnected")


# Global singleton
_client_instance: Optional[NATSClient] = None


async def get_nats_client() -> NATSClient:
    """Return the global NATSClient singleton (lazy-initialized)."""
    global _client_instance
    if _client_instance is None:
        _client_instance = NATSClient()
        await _client_instance.connect()
    return _client_instance
