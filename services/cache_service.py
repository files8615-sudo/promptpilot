import json
import hashlib
import logging
import asyncio
import os
from typing import Optional, Dict, Any

import re
import cachetools

logger = logging.getLogger(__name__)

_local_prompt_cache = cachetools.LRUCache(maxsize=1000)

ENABLE_APPROXIMATE_PROMPT_CACHE = os.getenv("ENABLE_APPROXIMATE_PROMPT_CACHE", "0").strip().lower() in {
    "1", "true", "yes", "on",
}

def _get_redis():
    """Lazy-load redis_client to avoid circular imports at module level."""
    try:
        from shared_state import get_cache_redis_client
        return get_cache_redis_client()
    except Exception:
        return None

class PromptCacheService:
    _FINGERPRINT_FIELDS = (
        "raw_prompt",
        "audience",
        "output_format",
        "tone",
        "domain",
        "chatbot_name",
        "constraints",
        "context_notes",
        "model_provider",
        "model_name",
        "ab_test_enabled",
        "compare_models",
        "competitive_context",
        "channel_focus",
        "budget_resources",
        "differentiation",
        "force_ui_requirements",
        "target_mode",
        "compression_enabled",
        "target_reduction_pct",
        "token_cap",
        "workflow_profile",
        "deployment_mode",
        "traffic_type",
        "baseline_provider",
        "baseline_model_name",
        "auto_fix_mode",
        "debug_mode",
        "enable_optimization",
    )

    @staticmethod
    def canonicalize_prompt(raw_prompt: str) -> str:
        """Strips whitespace cautiously, preserving code blocks and JSON structure to maximize cache hits."""
        if not raw_prompt:
            return ""
        
        # Split by markdown code boundaries or json-like curly braces
        blocks = re.split(r'(```.*?```|\{.*?\})', raw_prompt, flags=re.DOTALL)
        
        normalized_parts = []
        for block in blocks:
            if block.startswith('```') or block.startswith('{'):
                normalized_parts.append(block) # Preserve exactly
            else:
                # Normal text block: squish spaces and lowercase
                clean = re.sub(r'\s+', ' ', block)
                normalized_parts.append(clean.lower())
                
        return "".join(normalized_parts).strip()

    @classmethod
    def _normalize_value(cls, field: str, value: Any) -> Any:
        if value is None:
            return None
        if field == "raw_prompt" and isinstance(value, str):
            return cls.canonicalize_prompt(value)
        if isinstance(value, str):
            return re.sub(r"\s+", " ", value).strip().lower()
        if isinstance(value, list):
            return [cls._normalize_value(field, item) for item in value]
        if isinstance(value, dict):
            return {
                str(key): cls._normalize_value(str(key), nested)
                for key, nested in sorted(value.items(), key=lambda item: str(item[0]))
            }
        if isinstance(value, (bool, int, float)):
            return value
        return str(value)

    @classmethod
    def _request_fingerprint(cls, request_payload: Dict[str, Any]) -> tuple[str, str]:
        normalized: Dict[str, Any] = {}
        for field in cls._FINGERPRINT_FIELDS:
            if field not in request_payload:
                continue
            value = request_payload.get(field)
            if value in ("", [], {}):
                continue
            normalized[field] = cls._normalize_value(field, value)

        # Explicit context fingerprint avoids stale collisions when optional
        # context fields are semantically rich but sparse.
        context_payload = {
            "audience": normalized.get("audience"),
            "output_format": normalized.get("output_format"),
            "tone": normalized.get("tone"),
            "domain": normalized.get("domain"),
            "constraints": normalized.get("constraints"),
            "context_notes": normalized.get("context_notes"),
            "competitive_context": normalized.get("competitive_context"),
            "channel_focus": normalized.get("channel_focus"),
            "budget_resources": normalized.get("budget_resources"),
            "differentiation": normalized.get("differentiation"),
        }
        context_body = json.dumps(context_payload, sort_keys=True, separators=(",", ":"))
        normalized["context_hash"] = hashlib.sha256(context_body.encode("utf-8")).hexdigest()

        target_mode = str(normalized.get("target_mode") or "auto")
        body = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
        return target_mode, body

    @classmethod
    def _generate_key(
        cls,
        raw_prompt: str,
        target_mode: str = "auto",
        request_payload: Optional[Dict[str, Any]] = None,
        org_id: Optional[int] = None,
    ) -> str:
        if org_id is None:
            raise ValueError("org_id is required for cache operations")
        tenant = f"org:{int(org_id)}"
        if request_payload:
            normalized_mode, body = cls._request_fingerprint(request_payload)
            prompt_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
            return f"semantic_cache:v2:{tenant}:{normalized_mode}:{prompt_hash}"

        canon = cls.canonicalize_prompt(raw_prompt)
        prompt_hash = hashlib.sha256(canon.encode("utf-8")).hexdigest()
        return f"semantic_cache:{tenant}:{target_mode}:{prompt_hash}"

    @staticmethod
    def get_inflight_key(cache_key: str) -> str:
        return f"inflight:{cache_key}"

    @staticmethod
    def _cosine_similarity(text1: str, text2: str) -> float:
        import math
        from collections import Counter
        vec1 = Counter(text1.lower().split())
        vec2 = Counter(text2.lower().split())
        intersection = set(vec1.keys()) & set(vec2.keys())
        numerator = sum([vec1[x] * vec2[x] for x in intersection])
        sum1 = sum([vec1[x] ** 2 for x in vec1.keys()])
        sum2 = sum([vec2[x] ** 2 for x in vec2.keys()])
        denominator = math.sqrt(sum1) * math.sqrt(sum2)
        if not denominator:
            return 0.0
        return float(numerator) / denominator

    @staticmethod
    async def get_cached_analysis(
        raw_prompt: str = "",
        target_mode: str = "auto",
        request_payload: Optional[Dict[str, Any]] = None,
        org_id: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        if org_id is None:
            return None

        exact_key = PromptCacheService._generate_key(
            raw_prompt,
            target_mode,
            request_payload=request_payload,
            org_id=org_id,
        )

        redis_client = _get_redis()
        if not redis_client:
            return _local_prompt_cache.get(exact_key)

        # 1. First, try exact hash lookup for O(1) speed


        try:
            cached = await asyncio.wait_for(redis_client.get(exact_key), timeout=0.1)
            if cached:
                logger.info(f"Exact cache hit for prompt analysis: {exact_key}")
                result = json.loads(cached)
                result["cache_hit"] = True
                return result
        except Exception:
            pass

        # Approximate semantic reuse is opt-in only. Enterprise-safe default is
        # exact fingerprint matching so we do not replay stale or mis-scoped output.
        if not ENABLE_APPROXIMATE_PROMPT_CACHE or request_payload:
            return None

        try:
            semantic_index_key = f"semantic_cache_index:org:{int(org_id)}"
            recent_keys = await asyncio.wait_for(redis_client.lrange(semantic_index_key, 0, 100), timeout=0.2)
            for cache_key_bytes in recent_keys:
                cache_key = cache_key_bytes.decode('utf-8') if isinstance(cache_key_bytes, bytes) else str(cache_key_bytes)
                cached_data = await redis_client.get(cache_key)
                if not cached_data:
                    continue
                
                cached_json = json.loads(cached_data)
                cached_prompt = cached_json.get("_original_raw_prompt", "")
                
                if not cached_prompt:
                    continue
                    
                similarity = PromptCacheService._cosine_similarity(raw_prompt, cached_prompt)
                
                if similarity >= 0.95:
                    logger.info(f"Semantic cache hit (sim={similarity:.2f}) for: {cache_key}")
                    result = cached_json
                    result["cache_hit"] = True
                    result["cache_source"] = "approximate_prompt_cache"
                    return result
        except Exception as e:
            logger.error(f"Semantic cache lookup error: {e}")
            
        return None

    @staticmethod
    async def set_cached_analysis(
        raw_prompt: str,
        analysis_dict: Dict[str, Any],
        target_mode: str = "auto",
        ttl_seconds: int = 86400,
        request_payload: Optional[Dict[str, Any]] = None,
        org_id: Optional[int] = None,
    ) -> None:
        if org_id is None:
            return

        cache_key = PromptCacheService._generate_key(
            raw_prompt,
            target_mode,
            request_payload=request_payload,
            org_id=org_id,
        )

        redis_client = _get_redis()
        if not redis_client:
            if ENABLE_APPROXIMATE_PROMPT_CACHE and request_payload is None:
                analysis_dict["_original_raw_prompt"] = raw_prompt
            analysis_dict["_org_id"] = org_id
            _local_prompt_cache[cache_key] = analysis_dict
            return

        semantic_index_key = f"semantic_cache_index:org:{int(org_id)}"
        
        try:
            if ENABLE_APPROXIMATE_PROMPT_CACHE and request_payload is None:
                analysis_dict["_original_raw_prompt"] = raw_prompt
            analysis_dict["_org_id"] = org_id
            await asyncio.wait_for(redis_client.setex(cache_key, ttl_seconds, json.dumps(analysis_dict)), timeout=0.35)
            if ENABLE_APPROXIMATE_PROMPT_CACHE and request_payload is None:
                await redis_client.lpush(semantic_index_key, cache_key)
                await redis_client.ltrim(semantic_index_key, 0, 100)
            logger.info(f"Saved semantic analysis to cache: {cache_key}")
        except Exception as e:
            logger.error(f"Redis set error: {e}")
