import logging
from typing import Any, Optional
from services.redis_client_wrapper import get_redis_wrapper

logger = logging.getLogger(__name__)

class RuntimeEvaluationLayer:
    """
    Tracks evaluation statistics including optimization effectiveness,
    prompt improvements, user acceptance rates, retry rates, and satisfaction proxies.
    """
    def __init__(self, redis_client=None):
        self._redis = redis_client
        import threading
        self._in_memory_quality_lock = threading.Lock()
        self._in_memory_quality = {}
        self._local_provider_scores = {}

    async def record_provider_feedback(self, provider: str, score: float) -> None:
        """
        Record a prompt quality score or user rating for a specific provider.
        Keeps a rolling window of the last 20 evaluations in Redis.
        """
        r = self._get_client()
        p = provider.lower().strip()
        key = f"evaluation:provider_scores:{p}"
        
        # Local fallback tracking
        self._local_provider_scores = getattr(self, "_local_provider_scores", {})
        if p not in self._local_provider_scores:
            self._local_provider_scores[p] = []
        self._local_provider_scores[p].append(score)
        if len(self._local_provider_scores[p]) > 20:
            self._local_provider_scores[p].pop(0)

        # Record thread-safe local cache
        import threading
        self._in_memory_quality_lock = getattr(self, "_in_memory_quality_lock", threading.Lock())
        self._in_memory_quality = getattr(self, "_in_memory_quality", {})
        with self._in_memory_quality_lock:
            self._in_memory_quality[p] = sum(self._local_provider_scores[p]) / len(self._local_provider_scores[p])

        if not r:
            return

        try:
            pipe = r.pipeline()
            pipe.lpush(key, str(score))
            pipe.ltrim(key, 0, 19)
            pipe.expire(key, 86400 * 7) # TTL 7 days
            await pipe.execute()
            
            # Update the in-memory cache with the new Redis average asynchronously
            await self.update_provider_quality_cache(p)
        except Exception as exc:
            logger.debug("Failed to record provider feedback: %s", exc)

    async def update_provider_quality_cache(self, provider: str) -> None:
        r = self._get_client()
        if not r:
            return
        p = provider.lower().strip()
        key = f"evaluation:provider_scores:{p}"
        try:
            raw_scores = await r.lrange(key, 0, -1)
            if raw_scores:
                scores = [float(s.decode() if isinstance(s, bytes) else s) for s in raw_scores]
                avg = sum(scores) / len(scores)
                import threading
                self._in_memory_quality_lock = getattr(self, "_in_memory_quality_lock", threading.Lock())
                self._in_memory_quality = getattr(self, "_in_memory_quality", {})
                with self._in_memory_quality_lock:
                    self._in_memory_quality[p] = avg
        except Exception:
            pass

    def get_provider_quality_sync(self, provider: str, default_score: float) -> float:
        """
        Synchronously return the rolling average quality score for a provider.
        Falls back to default_score if no scores are recorded.
        """
        p = provider.lower().strip()
        self._in_memory_quality = getattr(self, "_in_memory_quality", {})
        # Check in-memory cache
        if p in self._in_memory_quality:
            return self._in_memory_quality[p]
            
        # Fallback to local memory dictionary if Redis wasn't read yet
        self._local_provider_scores = getattr(self, "_local_provider_scores", {})
        if p in self._local_provider_scores and self._local_provider_scores[p]:
            return sum(self._local_provider_scores[p]) / len(self._local_provider_scores[p])
            
        return default_score

    def _get_client(self):
        if self._redis:
            return self._redis
        wrapper = get_redis_wrapper()
        if wrapper and wrapper.health.is_available:
            return wrapper.get_raw_client()
        return None

    async def record_optimization(
        self,
        org_id: Optional[int],
        raw_score: float,
        optimized_score: float,
    ) -> None:
        """
        Record prompt optimization scores to calculate effectiveness.
        effectiveness = optimized_score / max(raw_score, 0.01)
        """
        r = self._get_client()
        if not r:
            return
        
        org_key = f"org:{org_id}" if org_id is not None else "global"
        effectiveness = optimized_score / max(raw_score, 0.01)
        improvement = optimized_score - raw_score

        try:
            pipe = r.pipeline()
            # Optimization effectiveness sum & count
            pipe.incrbyfloat(f"evaluation:opt_effectiveness_sum:{org_key}", effectiveness)
            pipe.incrby(f"evaluation:opt_effectiveness_count:{org_key}", 1)

            # Prompt improvement sum & count
            pipe.incrbyfloat(f"evaluation:prompt_improvement_sum:{org_key}", improvement)
            pipe.incrby(f"evaluation:prompt_improvement_count:{org_key}", 1)

            await pipe.execute()
        except Exception as exc:
            logger.debug("Failed to record optimization metrics: %s", exc)

    async def record_user_acceptance(self, org_id: Optional[int], accepted: bool) -> None:
        """
        Record user acceptance feedback (e.g. accepted optimized version).
        """
        r = self._get_client()
        if not r:
            return
        
        org_key = f"org:{org_id}" if org_id is not None else "global"
        try:
            if accepted:
                await r.incrby(f"evaluation:accepted_count:{org_key}", 1)
            else:
                await r.incrby(f"evaluation:rejected_count:{org_key}", 1)
        except Exception as exc:
            logger.debug("Failed to record user acceptance: %s", exc)

    async def record_retry(self, org_id: Optional[int], attempts: int) -> None:
        """
        Record total requests and execution retries.
        """
        r = self._get_client()
        if not r:
            return

        org_key = f"org:{org_id}" if org_id is not None else "global"
        try:
            pipe = r.pipeline()
            pipe.incrby(f"evaluation:total_requests:{org_key}", 1)
            pipe.incrby(f"evaluation:total_attempts:{org_key}", attempts)
            await pipe.execute()
        except Exception as exc:
            logger.debug("Failed to record retry frequency: %s", exc)

    async def record_satisfaction(self, org_id: Optional[int], rating: int) -> None:
        """
        Record satisfaction rating (1-5 scale).
        """
        r = self._get_client()
        if not r:
            return

        org_key = f"org:{org_id}" if org_id is not None else "global"
        try:
            pipe = r.pipeline()
            pipe.incrby(f"evaluation:rating_sum:{org_key}", rating)
            pipe.incrby(f"evaluation:rating_count:{org_key}", 1)
            await pipe.execute()
        except Exception as exc:
            logger.debug("Failed to record satisfaction: %s", exc)

    async def get_stats(self, org_id: Optional[int] = None) -> dict:
        """
        Compile and return evaluation stats.
        """
        r = self._get_client()
        org_key = f"org:{org_id}" if org_id is not None else "global"
        
        default_stats = {
            "optimization_effectiveness": 1.0,
            "average_prompt_improvement": 0.0,
            "user_acceptance_rate": 1.0,
            "retry_frequency": 1.0,
            "average_satisfaction": 5.0,
        }
        
        if not r:
            return default_stats

        try:
            # 1. Effectiveness
            eff_sum_raw = await r.get(f"evaluation:opt_effectiveness_sum:{org_key}")
            eff_cnt_raw = await r.get(f"evaluation:opt_effectiveness_count:{org_key}")
            eff_sum = float(eff_sum_raw) if eff_sum_raw else 0.0
            eff_cnt = int(eff_cnt_raw) if eff_cnt_raw else 0
            effectiveness = eff_sum / eff_cnt if eff_cnt > 0 else 1.0

            # 2. Improvement
            imp_sum_raw = await r.get(f"evaluation:prompt_improvement_sum:{org_key}")
            imp_cnt_raw = await r.get(f"evaluation:prompt_improvement_count:{org_key}")
            imp_sum = float(imp_sum_raw) if imp_sum_raw else 0.0
            imp_cnt = int(imp_cnt_raw) if imp_cnt_raw else 0
            improvement = imp_sum / imp_cnt if imp_cnt > 0 else 0.0

            # 3. User Acceptance
            acc_raw = await r.get(f"evaluation:accepted_count:{org_key}")
            rej_raw = await r.get(f"evaluation:rejected_count:{org_key}")
            acc = int(acc_raw) if acc_raw else 0
            rej = int(rej_raw) if rej_raw else 0
            acceptance_rate = acc / (acc + rej) if (acc + rej) > 0 else 1.0

            # 4. Retry
            req_raw = await r.get(f"evaluation:total_requests:{org_key}")
            att_raw = await r.get(f"evaluation:total_attempts:{org_key}")
            reqs = int(req_raw) if req_raw else 0
            atts = int(att_raw) if att_raw else 0
            retry_freq = atts / reqs if reqs > 0 else 1.0

            # 5. Satisfaction
            sat_sum_raw = await r.get(f"evaluation:rating_sum:{org_key}")
            sat_cnt_raw = await r.get(f"evaluation:rating_count:{org_key}")
            sat_sum = float(sat_sum_raw) if sat_sum_raw else 0.0
            sat_cnt = int(sat_cnt_raw) if sat_cnt_raw else 0
            satisfaction = sat_sum / sat_cnt if sat_cnt > 0 else 5.0

            return {
                "optimization_effectiveness": round(effectiveness, 4),
                "average_prompt_improvement": round(improvement, 4),
                "user_acceptance_rate": round(acceptance_rate, 4),
                "retry_frequency": round(retry_freq, 4),
                "average_satisfaction": round(satisfaction, 2),
            }
        except Exception as exc:
            logger.warning("Failed to load evaluation stats: %s", exc)
            return default_stats

_eval_singleton = None

def get_evaluation_layer(redis_client=None) -> RuntimeEvaluationLayer:
    global _eval_singleton
    if _eval_singleton is None:
        _eval_singleton = RuntimeEvaluationLayer(redis_client=redis_client)
    return _eval_singleton
