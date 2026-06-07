import json
import time
import logging
from typing import Optional, List, Dict
from services.redis_client_wrapper import get_redis_wrapper

logger = logging.getLogger(__name__)

class ProviderHealthTracker:
    """
    Tracks rolling error rates and latencies for AI providers in Redis.
    Uses sliding window of recent attempts to dynamically mark a provider as degraded.
    """
    def __init__(self, window_size: int = 20, error_threshold: float = 0.3, degrade_ttl: int = 120):
        self.window_size = window_size
        self.error_threshold = error_threshold
        self.degrade_ttl = degrade_ttl
        # Local memory fallback tracking for test safety
        self._local_attempts_list: dict[str, list[bool]] = {}
        self._local_last_transition: dict[str, float] = {}
        self._local_degraded: dict[str, float] = {}

    def _get_keys(self, provider: str, model: str) -> tuple[str, str, str, str]:
        # Standardize names
        p = provider.lower().strip()
        m = model.lower().strip()
        return (
            f"health:{p}:{m}:attempts",
            f"health:{p}:{m}:degraded",
            f"health:{p}:{m}:last_transition",
            f"health:{p}:{m}:was_degraded",
        )

    async def record_attempt(self, provider: str, model: str, success: bool, latency_ms: int, error_type: Optional[str] = None):
        wrapper = get_redis_wrapper()
        now = time.time()
        
        if not wrapper.health.is_available:
            # Local memory health evaluation for tests / fallback
            key = f"{provider.lower().strip()}:{model.lower().strip()}"
            if key not in self._local_attempts_list:
                self._local_attempts_list[key] = []
            self._local_attempts_list[key].append(success)
            if len(self._local_attempts_list[key]) > self.window_size:
                self._local_attempts_list[key].pop(0)

            # Analyze local window
            attempts_in_window = self._local_attempts_list[key]
            if len(attempts_in_window) >= 5:
                failures = sum(1 for s in attempts_in_window if not s)
                err_rate = failures / len(attempts_in_window)
                if err_rate >= self.error_threshold:
                    last_trans = self._local_last_transition.get(key, 0.0)
                    if now - last_trans >= 30.0:
                        self._local_degraded[key] = now
                        self._local_last_transition[key] = now
                        logger.warning("ProviderHealthTracker: [Local] Degraded state detected for %s. Error rate: %.2f", key, err_rate)
            return

        attempts_key, degraded_key, last_trans_key, was_deg_key = self._get_keys(provider, model)
        attempt_data = {
            "success": success,
            "latency_ms": latency_ms,
            "error_type": error_type or "",
            "timestamp": now
        }

        try:
            r = wrapper.get_raw_client()
            if not r:
                return

            pipe = r.pipeline()
            # Push attempt to list
            pipe.lpush(attempts_key, json.dumps(attempt_data))
            # Trim list to keep only the sliding window
            pipe.ltrim(attempts_key, 0, self.window_size - 1)
            # Expire attempts list after 10 minutes of inactivity
            pipe.expire(attempts_key, 600)
            await pipe.execute()

            # Analyze window to see if we should degrade
            await self._evaluate_health(provider, model)
        except Exception as exc:
            logger.debug("Failed to record provider attempt in health tracker: %s", exc)

    async def _evaluate_health(self, provider: str, model: str):
        wrapper = get_redis_wrapper()
        attempts_key, degraded_key, last_trans_key, was_deg_key = self._get_keys(provider, model)
        r = wrapper.get_raw_client()
        if not r:
            return

        try:
            raw_attempts = await r.lrange(attempts_key, 0, -1)
            if not raw_attempts or len(raw_attempts) < 5:
                # Not enough data to judge degradation
                return

            attempts = [json.loads(raw.decode() if isinstance(raw, bytes) else raw) for raw in raw_attempts]
            failures = sum(1 for a in attempts if not a["success"])
            error_rate = failures / len(attempts)

            if error_rate >= self.error_threshold:
                now = time.time()
                # Check 30s route stability cooldown
                try:
                    last_trans_raw = await r.get(last_trans_key)
                    last_trans = float(last_trans_raw) if last_trans_raw else 0.0
                except Exception:
                    last_trans = 0.0

                if now - last_trans < 30.0:
                    logger.info(
                        "ProviderHealthTracker: Skip degradation for %s/%s due to route stability cooldown (elapsed: %.1fs < 30s)",
                        provider, model, now - last_trans
                    )
                    return

                logger.warning(
                    "ProviderHealthTracker: Degraded state detected for %s/%s. Error rate: %.2f (failures: %d/%d)",
                    provider, model, error_rate, failures, len(attempts)
                )
                # Set degraded key with TTL
                pipe = r.pipeline()
                pipe.setex(degraded_key, self.degrade_ttl, "1")
                pipe.setex(was_deg_key, self.degrade_ttl + 30, "1")
                pipe.set(last_trans_key, str(now))
                await pipe.execute()
        except Exception as exc:
            logger.debug("Failed to evaluate provider health: %s", exc)

    async def is_degraded(self, provider: str, model: str) -> bool:
        key = f"{provider.lower().strip()}:{model.lower().strip()}"
        wrapper = get_redis_wrapper()
        now = time.time()
        
        if not wrapper.health.is_available:
            deg_time = self._local_degraded.get(key, 0.0)
            if deg_time > 0.0:
                if now - deg_time < self.degrade_ttl:
                    return True
                else:
                    # Quarantine expired locally
                    self._local_degraded.pop(key, None)
                    self._local_last_transition[key] = now
                    logger.info("ProviderHealthTracker: [Local] %s quarantine ended. Transitioned to healthy.", key)
            return False

        attempts_key, degraded_key, last_trans_key, was_deg_key = self._get_keys(provider, model)
        try:
            r = wrapper.get_raw_client()
            if not r:
                return False
            is_deg = await r.get(degraded_key)
            if is_deg is not None:
                return True

            # If not degraded but was_degraded is still in Redis, quarantine just ended.
            was_deg = await r.get(was_deg_key)
            if was_deg is not None:
                pipe = r.pipeline()
                pipe.set(last_trans_key, str(now))
                pipe.delete(was_deg_key)
                await pipe.execute()
                logger.info("ProviderHealthTracker: %s/%s quarantine ended. Transitioned to healthy.", provider, model)

            return False
        except Exception:
            return False

    async def get_all_provider_metrics(self) -> dict:
        wrapper = get_redis_wrapper()
        if not wrapper.health.is_available:
            return {}
            
        r = wrapper.get_raw_client()
        if not r:
            return {}
            
        try:
            keys = await r.keys("health:*:attempts")
            metrics = {}
            for key in keys:
                key_str = key.decode() if isinstance(key, bytes) else key
                parts = key_str.split(":")
                if len(parts) >= 4:
                    provider = parts[1]
                    model = parts[2]
                    
                    raw_attempts = await r.lrange(key_str, 0, -1)
                    if not raw_attempts:
                        continue
                        
                    attempts = [json.loads(raw.decode() if isinstance(raw, bytes) else raw) for raw in raw_attempts]
                    total = len(attempts)
                    successes = sum(1 for a in attempts if a["success"])
                    success_rate = (successes / total) if total > 0 else 1.0
                    
                    latencies = [a["latency_ms"] for a in attempts if a["latency_ms"] > 0]
                    avg_latency = (sum(latencies) / len(latencies)) if latencies else 0.0
                    
                    if provider not in metrics:
                        metrics[provider] = {}
                    metrics[provider][model] = {
                        "success_rate": round(success_rate, 4),
                        "avg_latency_ms": round(avg_latency, 2),
                        "total_attempts": total
                    }
            return metrics
        except Exception as exc:
            logger.error("Failed to get provider metrics: %s", exc)
            return {}

provider_health_tracker = ProviderHealthTracker()
