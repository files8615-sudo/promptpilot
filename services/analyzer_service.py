from __future__ import annotations

from dataclasses import asdict

from domain.models import PromptAnalysis, PromptRequest
from services.analyzer import HeuristicPromptAnalyzer
from services.memoization import TTLMemo, stable_hash


class AnalyzerService:
    def __init__(self, memo_ttl_seconds: float = 180.0):
        self.analyzer = HeuristicPromptAnalyzer()
        self.memo = TTLMemo(ttl_seconds=memo_ttl_seconds, max_items=4000)

    async def analyze(self, request: PromptRequest) -> PromptAnalysis:
        key = stable_hash({"service": "analyze", **asdict(request)})
        cached = self.memo.get(key)
        if cached is not None:
            return cached
        
        # Offload CPU-heavy regex and AST analysis to the process pool
        from services.async_runtime.process_pool import get_process_pool
        pool = get_process_pool()
        analysis = await pool.run_in_pool(self.analyzer.analyze, request)
        
        self.memo.set(key, analysis)
        return analysis
