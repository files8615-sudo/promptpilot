import logging
import time
import asyncio
import json
from typing import Dict, Any
from redis.asyncio import Redis

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class ContinuousEvaluator:
    """
    Runtime Benchmarking Harness to test providers iteratively,
    measure latency, and update capability matrices.
    """
    def __init__(self, redis_client: Redis):
        self.redis = redis_client
        self.providers = ["openai-gpt4", "anthropic-claude3", "google-gemini", "meta-llama3"]
        self.standard_prompts = [
            {"id": "math_01", "prompt": "Solve: 25 * 48"},
            {"id": "logic_01", "prompt": "If A is B and B is C, is A C?"},
            {"id": "creative_01", "prompt": "Write a haiku about artificial intelligence."}
        ]
        self.matrix_key = "benchmarking:capability_matrix"

    async def simulate_provider_call(self, provider: str, prompt: str) -> Dict[str, Any]:
        """
        Simulate calling an external provider API. 
        In production, replace this with actual HTTP clients (e.g. httpx).
        """
        import random
        # Mock network latency
        delay = random.uniform(0.1, 1.5)
        await asyncio.sleep(delay)
        
        return {
            "provider": provider,
            "latency_ms": round(delay * 1000, 2),
            "status": "success",
            "response": f"Mock response from {provider} for '{prompt[:10]}...'"
        }

    async def run_nightly_benchmark(self) -> None:
        """
        Loops through standard prompts, sends them to providers, measures latency,
        compares responses, and updates the capability matrix in Redis.
        """
        logger.info("Starting nightly benchmark run...")
        
        matrix_updates = {}
        
        try:
            for prompt_data in self.standard_prompts:
                prompt_id = prompt_data["id"]
                prompt_text = prompt_data["prompt"]
                logger.info(f"Benchmarking prompt: {prompt_id}")
                
                for provider in self.providers:
                    try:
                        response_data = await self.simulate_provider_call(provider, prompt_text)
                        
                        latency = response_data.get("latency_ms", 0.0)
                        status = response_data.get("status", "failed")
                        
                        if provider not in matrix_updates:
                            matrix_updates[provider] = {
                                "total_latency_ms": 0.0,
                                "success_count": 0,
                                "tests_run": 0
                            }
                        
                        matrix_updates[provider]["tests_run"] += 1
                        if status == "success":
                            matrix_updates[provider]["success_count"] += 1
                            matrix_updates[provider]["total_latency_ms"] += latency
                            
                    except Exception as e:
                        logger.error(f"Error calling {provider} for prompt {prompt_id}: {e}", exc_info=True)
                        if provider not in matrix_updates:
                            matrix_updates[provider] = {"total_latency_ms": 0.0, "success_count": 0, "tests_run": 1}
                        else:
                            matrix_updates[provider]["tests_run"] += 1

            # Aggregate and format results
            capability_matrix = await self._fetch_current_matrix()
            
            for provider, metrics in matrix_updates.items():
                tests_run = metrics["tests_run"]
                success_count = metrics["success_count"]
                avg_latency = metrics["total_latency_ms"] / success_count if success_count > 0 else -1
                
                capability_matrix[provider] = {
                    "average_latency_ms": round(avg_latency, 2),
                    "success_rate": round(success_count / tests_run, 4) if tests_run > 0 else 0.0,
                    "last_updated": time.time()
                }
            
            await self._save_matrix(capability_matrix)
            logger.info("Nightly benchmark run completed successfully.")
            
        except Exception as e:
            logger.error(f"Nightly benchmark run failed: {e}", exc_info=True)
            raise

    async def _fetch_current_matrix(self) -> Dict[str, Any]:
        try:
            data = await self.redis.get(self.matrix_key)
            if data:
                return json.loads(data)
            return {}
        except Exception as e:
            logger.warning(f"Could not fetch capability matrix from Redis: {e}")
            return {}

    async def _save_matrix(self, matrix: Dict[str, Any]) -> None:
        try:
            await self.redis.set(self.matrix_key, json.dumps(matrix))
            logger.info(f"Capability matrix updated in Redis at key '{self.matrix_key}'")
        except Exception as e:
            logger.error(f"Failed to save capability matrix to Redis: {e}", exc_info=True)
            raise
