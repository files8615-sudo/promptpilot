from __future__ import annotations

from typing import List
from prompt_intelligence_engine.app.core.logging import get_logger


logger = get_logger("prompt_refiner")


class PromptRefiner:
    async def refine_prompt(self, current_prompt: str, improvements: List[str]) -> str:
        """Produce a refined prompt by appending improvement instructions.

        This is intentionally simple: production systems may call a dedicated
        summarization or compression model to rewrite prompts.
        """
        try:
            if not improvements:
                return current_prompt

            additions = "\n\nRefinement requests:\n"
            for idx, imp in enumerate(improvements, start=1):
                additions += f"{idx}. {imp}\n"

            refined = current_prompt + additions
            return refined
        except Exception:
            logger.exception("refine.failed")
            return current_prompt
