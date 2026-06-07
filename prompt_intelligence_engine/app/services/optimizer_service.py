from __future__ import annotations

from prompt_intelligence_engine.app.domain.models import EvaluationResult, PromptBundle, PromptRequest, OptimizationResult


class OptimizerService:
    async def optimize(self, request: PromptRequest, bundle: PromptBundle, evaluation: EvaluationResult, attempt: int) -> OptimizationResult:
        if evaluation.passed:
            return OptimizationResult(
                optimized_prompt=bundle.user_prompt,
                revision_notes=["Evaluation passed; no revision required."],
                final_score=evaluation.score,
            )

        revision_notes = [
            f"Attempt {attempt} did not meet threshold.",
            *evaluation.reasons,
            "Tighten instructions, improve output structure, and preserve intent.",
        ]
        revised_prompt = (
            bundle.user_prompt
            + "\n\nRevision requirements:\n"
            + "\n".join(f"- {note}" for note in revision_notes)
        )
        return OptimizationResult(optimized_prompt=revised_prompt, revision_notes=revision_notes, final_score=evaluation.score)