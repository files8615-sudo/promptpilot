from __future__ import annotations

from domain.models import PromptAnalysis, PromptRequest
from services.evaluator import PromptEvaluator, validate_mode_compliance


class EvaluatorService:
    def __init__(self):
        self.evaluator = PromptEvaluator()

    def score_bundle(self, best_prompt: str, variants, analysis: PromptAnalysis, request: PromptRequest):
        return self.evaluator.evaluate_bundle(best_prompt, variants, analysis, request)

    def mode_compliance(self, mode: str, prompt_text: str):
        return validate_mode_compliance(mode, prompt_text)

    def predictability(self, prompt_text: str, analysis: PromptAnalysis, mode_compliance: dict):
        return self.evaluator.predictability_report(prompt_text, analysis, mode_compliance)
