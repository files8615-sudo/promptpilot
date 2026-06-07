from pydantic import BaseModel, Field, validator
from typing import Dict, List, Optional
import json

class RoutingConfigSchema(BaseModel):
    fallback_chain: List[str] = Field(..., min_items=1)
    latency_threshold_ms: int = Field(..., gt=0, le=10000)
    adaptive_retries: bool = True
    
class PricingConfigSchema(BaseModel):
    markup_pct: float = Field(..., ge=0, le=100)
    premium_routing_enabled: bool = False

class SLOConfigSchema(BaseModel):
    p95_latency_target_ms: int = Field(..., gt=0)
    max_error_rate_pct: float = Field(..., ge=0, le=100)

class GlobalRuntimeConfig(BaseModel):
    version: str = Field(..., regex=r"^v\d+$")
    routing: RoutingConfigSchema
    pricing: PricingConfigSchema
    slo: SLOConfigSchema
    kill_switches: Dict[str, bool] = Field(default_factory=dict)
    
    @validator("kill_switches")
    def validate_kill_switches(cls, v):
        allowed_keys = {"disable_semantic_cache", "force_openai_bypass"}
        for k in v.keys():
            if k not in allowed_keys:
                raise ValueError(f"Unknown kill switch: {k}")
        return v

    def to_signed_payload(self) -> str:
        # Deterministic serialization for signing
        return json.dumps(self.dict(), sort_keys=True)
