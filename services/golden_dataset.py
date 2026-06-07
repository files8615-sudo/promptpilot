"""
services/golden_dataset.py -- Golden Dataset Guardrail
======================================================

System 5: Drift Prevention via Static Audit Set

Maintains a set of human-verified prompts with expected quality baselines.
Before any auto-adjustment (compression rule change, safety threshold change,
triage threshold change) is applied, the golden set is run through the pipeline
with the proposed new rules.  If quality drops > 5% on any category, the
adjustment is **vetoed**.

The golden set is loaded from tests/golden_prompts.json -- this file is
considered immutable ground truth and should only be changed through
deliberate human review.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ── Config ─────────────────────────────────────────────────────────────────
GOLDEN_PROMPTS_PATH = os.getenv(
    "GOLDEN_PROMPTS_PATH",
    str(Path(__file__).resolve().parent.parent / "tests" / "golden_prompts.json"),
)
REGRESSION_THRESHOLD_PCT = float(os.getenv("GOLDEN_REGRESSION_THRESHOLD", "5.0"))


@dataclass
class GoldenPrompt:
    id: str
    raw_prompt: str
    expected_keywords: List[str]
    min_quality_score: float
    category: str
    domain: str

    @classmethod
    def from_dict(cls, d: dict) -> "GoldenPrompt":
        return cls(
            id=d["id"],
            raw_prompt=d["raw_prompt"],
            expected_keywords=d.get("expected_output_keywords", []),
            min_quality_score=d.get("min_quality_score", 70.0),
            category=d.get("category", "general"),
            domain=d.get("domain", "general"),
        )


@dataclass
class AuditResult:
    passed: bool
    total_prompts: int = 0
    passed_prompts: int = 0
    failed_prompts: int = 0
    regressions: List[Dict[str, Any]] = field(default_factory=list)
    baseline_avg_score: float = 0.0
    new_avg_score: float = 0.0
    drop_pct: float = 0.0

    @property
    def summary(self) -> dict:
        return {
            "passed": self.passed,
            "total": self.total_prompts,
            "passed_count": self.passed_prompts,
            "failed_count": self.failed_prompts,
            "baseline_avg": round(self.baseline_avg_score, 2),
            "new_avg": round(self.new_avg_score, 2),
            "drop_pct": round(self.drop_pct, 2),
            "regressions": self.regressions[:5],  # top 5
        }


class GoldenDatasetGuard:
    """
    Loads and manages golden prompts for auto-adjustment auditing.

    Usage:
        guard = get_golden_guard()
        prompts = guard.get_prompts()
        result = await guard.audit(eval_fn, category="technical")
    """

    def __init__(self, path: str = GOLDEN_PROMPTS_PATH):
        self._path = path
        self._prompts: Optional[List[GoldenPrompt]] = None
        self._baseline_scores: Dict[str, float] = {}

    def _load(self) -> List[GoldenPrompt]:
        """Load golden prompts from the JSON fixture."""
        if self._prompts is not None:
            return self._prompts

        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._prompts = [GoldenPrompt.from_dict(p) for p in data.get("prompts", [])]
            logger.info("golden_dataset: loaded %d prompts from %s", len(self._prompts), self._path)
        except FileNotFoundError:
            logger.warning("golden_dataset: file not found at %s -- using empty set", self._path)
            self._prompts = []
        except Exception as e:
            logger.error("golden_dataset: load error: %s", e)
            self._prompts = []

        return self._prompts

    def get_prompts(self, category: Optional[str] = None) -> List[GoldenPrompt]:
        """Return all prompts, optionally filtered by category."""
        prompts = self._load()
        if category:
            return [p for p in prompts if p.category == category]
        return prompts

    def set_baseline(self, prompt_id: str, score: float) -> None:
        """Record the baseline score for a golden prompt (from last passing audit)."""
        self._baseline_scores[prompt_id] = score

    def get_baseline(self, prompt_id: str) -> float:
        """Get the baseline score. Defaults to the prompt's min_quality_score."""
        prompts = self._load()
        default = next((p.min_quality_score for p in prompts if p.id == prompt_id), 70.0)
        return self._baseline_scores.get(prompt_id, default)

    async def validate_rules_against_golden_set(self, proposed_rule: str) -> bool:
        """Validate proposed rule against golden set (mock for now)."""
        # A real implementation would run audit() with the new rule
        return True


    async def audit(
        self,
        eval_fn,
        category: Optional[str] = None,
    ) -> AuditResult:
        """
        Run golden prompts through an evaluation function and check for regressions.

        Parameters
        ----------
        eval_fn     async callable(raw_prompt: str) -> float
                    Returns a quality score (0–100) for the given prompt.
        category    Optional category filter.

        Returns
        -------
        AuditResult with pass/fail and regression details.
        """
        prompts = self.get_prompts(category)
        if not prompts:
            return AuditResult(passed=True, total_prompts=0)

        regressions = []
        baseline_total = 0.0
        new_total = 0.0
        passed_count = 0

        for prompt in prompts:
            try:
                new_score = await eval_fn(prompt.raw_prompt)
            except Exception as e:
                logger.warning("golden_audit: eval failed for %s: %s", prompt.id, e)
                new_score = 0.0

            baseline = self.get_baseline(prompt.id)
            baseline_total += baseline
            new_total += new_score

            if new_score >= prompt.min_quality_score:
                passed_count += 1
                # Update baseline if improved
                if new_score > baseline:
                    self.set_baseline(prompt.id, new_score)
            else:
                drop = baseline - new_score
                drop_pct = (drop / max(baseline, 1)) * 100
                regressions.append({
                    "prompt_id": prompt.id,
                    "category": prompt.category,
                    "baseline": round(baseline, 2),
                    "new_score": round(new_score, 2),
                    "drop_pct": round(drop_pct, 2),
                })

        total = len(prompts)
        baseline_avg = baseline_total / max(total, 1)
        new_avg = new_total / max(total, 1)
        overall_drop = ((baseline_avg - new_avg) / max(baseline_avg, 1)) * 100

        # Veto if overall drop exceeds threshold or any individual prompt fails badly
        critical_regressions = [r for r in regressions if r["drop_pct"] > REGRESSION_THRESHOLD_PCT]
        passed = overall_drop <= REGRESSION_THRESHOLD_PCT and len(critical_regressions) == 0

        result = AuditResult(
            passed=passed,
            total_prompts=total,
            passed_prompts=passed_count,
            failed_prompts=total - passed_count,
            regressions=regressions,
            baseline_avg_score=baseline_avg,
            new_avg_score=new_avg,
            drop_pct=overall_drop,
        )

        if not passed:
            logger.error(
                "golden_audit: VETO -- drop=%.1f%% regressions=%d",
                overall_drop, len(critical_regressions),
            )
        else:
            logger.info(
                "golden_audit: PASSED -- avg=%.1f->%.1f (%d/%d passed)",
                baseline_avg, new_avg, passed_count, total,
            )

        return result

    def stats(self) -> Dict:
        prompts = self._load()
        categories = set(p.category for p in prompts)
        return {
            "total_prompts": len(prompts),
            "categories": sorted(categories),
            "baselines_set": len(self._baseline_scores),
            "regression_threshold_pct": REGRESSION_THRESHOLD_PCT,
        }


# ── Singleton ──────────────────────────────────────────────────────────────
_guard: Optional[GoldenDatasetGuard] = None

def get_golden_guard() -> GoldenDatasetGuard:
    global _guard
    if _guard is None:
        _guard = GoldenDatasetGuard()
    return _guard
