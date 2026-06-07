from __future__ import annotations

import re
from typing import Dict, Any
from prompt_intelligence_engine.app.domain.models import PromptRequest, PromptBundle
from prompt_intelligence_engine.app.core.logging import get_logger


logger = get_logger("evaluator")


class EvaluatorService:
    """Simple asynchronous evaluator scaffold.

    Returns a dict with:
      - score: int (0-100)
      - issues: list[str]
      - improvements: list[str]
    """

    async def evaluate_output(self, request: PromptRequest, bundle: PromptBundle, execution_artifact) -> Dict[str, Any]:
        try:
            output = getattr(execution_artifact, "raw_output", "") or str(getattr(execution_artifact, "content", ""))
            # normalize
            text = output.strip()
            issues: list[str] = []
            improvements: list[str] = []

            # basic checks
            if not text:
                issues.append("empty_output")
                score = 0
                improvements.append("Produce a non-empty response. Include requested information.")
                return {"score": score, "issues": issues, "improvements": improvements}

            # length heuristic
            word_count = len(re.findall(r"\w+", text))
            if word_count < 20:
                issues.append("too_short")
                improvements.append("Expand the response with more detail and examples.")

            # keyword overlap heuristic between prompt and response
            prompt_text = bundle.user_prompt if hasattr(bundle, "user_prompt") else ""
            prompt_words = set(re.findall(r"\w+", prompt_text.lower()))
            response_words = set(re.findall(r"\w+", text.lower()))
            overlap = len(prompt_words & response_words)
            overlap_ratio = overlap / max(1, len(prompt_words))

            # compute score: base on overlap and length
            score = int(min(100, max(0, (overlap_ratio * 70) + min(30, word_count / 5))))

            # missing explicit request detection
            if "list" in prompt_text.lower() and "-" not in text and "1." not in text:
                issues.append("missing_list_format")
                improvements.append("Return results as a numbered or bulleted list.")

            # suggested improvements: be more specific, add examples, enforce format
            if "example" not in text.lower() and word_count < 100:
                improvements.append("Add a short example to clarify the output.")

            # normalize score boundaries
            score = max(0, min(100, score))

            return {"score": score, "issues": issues, "improvements": improvements}
        except Exception:
            logger.exception("evaluation.failed")
            return {"score": 0, "issues": ["evaluation_error"], "improvements": ["Retry with clearer instructions."]}
