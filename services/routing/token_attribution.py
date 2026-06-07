"""
Token-Level Cost Attribution

Enterprise observability layer: tracks exactly *what* caused token bloat.
Records system, history, retrieval, workspace, and output tokens per request.
"""

from __future__ import annotations

import collections
import logging
import threading
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

@dataclass
class TokenBreakdown:
    system_prompt_tokens: int = 0
    history_tokens: int = 0
    retrieval_chunk_tokens: int = 0
    tool_schema_tokens: int = 0
    user_prompt_tokens: int = 0
    workspace_memory_tokens: int = 0
    output_tokens: int = 0
    unused_output_budget: int = 0  # allocated - actual (waste detection)
    
    @property
    def total_input_tokens(self) -> int:
        return (
            self.system_prompt_tokens +
            self.history_tokens +
            self.retrieval_chunk_tokens +
            self.tool_schema_tokens +
            self.user_prompt_tokens +
            self.workspace_memory_tokens
        )
        
    @property
    def total_tokens(self) -> int:
        return self.total_input_tokens + self.output_tokens


class TokenAttributor:
    """Tracks token breakdowns per request and aggregates them by tenant."""
    
    def __init__(self, max_history_per_tenant: int = 1000) -> None:
        self._lock = threading.RLock()
        self._max_history = max_history_per_tenant
        # Map of tenant -> deque of TokenBreakdown
        self._tenant_records: Dict[str, collections.deque] = collections.defaultdict(
            lambda: collections.deque(maxlen=self._max_history)
        )

    def record(self, request_id: str, tenant: str, breakdown: TokenBreakdown) -> None:
        """Record a token breakdown for a specific tenant request."""
        with self._lock:
            tenant_key = (tenant or "default").lower()
            self._tenant_records[tenant_key].append(breakdown)
            logger.debug(
                "Recorded token attribution for %s (req=%s): total_in=%d, out=%d",
                tenant_key, request_id, breakdown.total_input_tokens, breakdown.output_tokens
            )

    def get_top_cost_drivers(self, tenant: str, n: int = 3) -> List[Dict[str, float]]:
        """Returns the top N token cost sources as average percentages over recent history."""
        with self._lock:
            tenant_key = (tenant or "default").lower()
            records = self._tenant_records.get(tenant_key, [])
            
            if not records:
                return []
                
            totals = {
                "system_prompt": 0,
                "history": 0,
                "retrieval": 0,
                "tool_schema": 0,
                "user_prompt": 0,
                "workspace": 0,
            }
            total_input = 0
            
            for rec in records:
                totals["system_prompt"] += rec.system_prompt_tokens
                totals["history"] += rec.history_tokens
                totals["retrieval"] += rec.retrieval_chunk_tokens
                totals["tool_schema"] += rec.tool_schema_tokens
                totals["user_prompt"] += rec.user_prompt_tokens
                totals["workspace"] += rec.workspace_memory_tokens
                total_input += rec.total_input_tokens
                
            if total_input == 0:
                return []
                
            # Convert to percentages
            pcts = {k: (v / total_input) * 100 for k, v in totals.items()}
            
            # Sort by percentage descending
            sorted_drivers = sorted(pcts.items(), key=lambda item: item[1], reverse=True)
            
            result = []
            for k, v in sorted_drivers[:n]:
                result.append({"component": k, "percentage": round(v, 2)})
                
            return result

    def get_waste_report(self, tenant: str) -> Dict[str, float]:
        """Aggregate unused output budget to detect over-allocation waste."""
        with self._lock:
            tenant_key = (tenant or "default").lower()
            records = self._tenant_records.get(tenant_key, [])
            
            if not records:
                return {"total_unused_tokens": 0, "avg_unused_per_request": 0.0, "waste_pct": 0.0}
                
            total_unused = sum(r.unused_output_budget for r in records if r.unused_output_budget > 0)
            total_allocated = sum((r.output_tokens + r.unused_output_budget) for r in records)
            
            waste_pct = (total_unused / total_allocated * 100) if total_allocated > 0 else 0.0
            
            return {
                "total_unused_tokens": total_unused,
                "avg_unused_per_request": round(total_unused / len(records), 1),
                "waste_pct": round(waste_pct, 2)
            }
            
    def get_aggregate_stats(self, tenant: str) -> Dict[str, float]:
        """Returns average tokens per category."""
        with self._lock:
            tenant_key = (tenant or "default").lower()
            records = self._tenant_records.get(tenant_key, [])
            
            if not records:
                return {}
                
            count = len(records)
            return {
                "avg_system_prompt_tokens": round(sum(r.system_prompt_tokens for r in records) / count, 1),
                "avg_history_tokens": round(sum(r.history_tokens for r in records) / count, 1),
                "avg_retrieval_tokens": round(sum(r.retrieval_chunk_tokens for r in records) / count, 1),
                "avg_tool_schema_tokens": round(sum(r.tool_schema_tokens for r in records) / count, 1),
                "avg_user_prompt_tokens": round(sum(r.user_prompt_tokens for r in records) / count, 1),
                "avg_workspace_tokens": round(sum(r.workspace_memory_tokens for r in records) / count, 1),
                "avg_output_tokens": round(sum(r.output_tokens for r in records) / count, 1),
                "avg_total_tokens": round(sum(r.total_tokens for r in records) / count, 1),
                "sample_size": count
            }

# Global singleton
_token_attributor: Optional[TokenAttributor] = None

def get_token_attributor() -> TokenAttributor:
    global _token_attributor
    if _token_attributor is None:
        _token_attributor = TokenAttributor()
    return _token_attributor
