/**
 * pipeline/EfficiencyScoreEngine.ts
 * ───────────────────────────────────
 * Computes the AI Efficiency Score™ from an existing PipelineResult.
 *
 * North Star formula (v2 — aligned to Task Success):
 *   TaskSuccess      × 0.35   ← TaskSuccessMonitor result
 *   ContextQuality   × 0.25   ← token reduction %
 *   CostEfficiency   × 0.20   ← CostIntelligence grade
 *   SecuritySafety   × 0.10   ← SecurityScanner result
 *   ModelSelection   × 0.10   ← ModelRouter fit
 *
 * Pure function — no network, no side effects, < 60ms.
 */

export type EfficiencyGrade = 'A+' | 'A' | 'B' | 'C' | 'D' | 'F';

export interface EfficiencyBreakdown {
  taskSuccess:    number;   // 0–100
  contextQuality: number;   // 0–100
  costEfficiency: number;   // 0–100
  securitySafety: number;   // 0–100
  modelSelection: number;   // 0–100
}

export interface EfficiencyScoreResult {
  score:     number;             // 0–100 weighted average
  grade:     EfficiencyGrade;
  breakdown: EfficiencyBreakdown;
  tip:       string;             // actionable improvement tip
}

// ── Grade boundaries ──────────────────────────────────────────────────────────
function toGrade(score: number): EfficiencyGrade {
  if (score >= 90) { return 'A+'; }
  if (score >= 80) { return 'A'; }
  if (score >= 70) { return 'B'; }
  if (score >= 55) { return 'C'; }
  if (score >= 40) { return 'D'; }
  return 'F';
}

// ── Cost grade → 0-100 ────────────────────────────────────────────────────────
function costGradeToScore(grade: string | undefined): number {
  switch ((grade ?? '').toUpperCase()) {
    case 'A+': return 100;
    case 'A':  return 88;
    case 'B':  return 75;
    case 'C':  return 60;
    case 'D':  return 45;
    default:   return 50;
  }
}

// ── Token reduction → context quality score ────────────────────────────────────
function tokenReductionToScore(pct: number): number {
  if (pct >= 70) { return 100; }
  if (pct >= 50) { return 88; }
  if (pct >= 30) { return 72; }
  if (pct >= 15) { return 58; }
  if (pct >= 5)  { return 44; }
  return 30;
}

// ── Actionable tip based on weakest dimension ─────────────────────────────────
function worstDimensionTip(b: EfficiencyBreakdown): string {
  const dims: [number, string][] = [
    [b.taskSuccess,    'Use AI Context Lock to focus on relevant files and improve task success.'],
    [b.contextQuality, 'Open fewer files before optimizing — tighter context means bigger token savings.'],
    [b.costEfficiency, 'Try a cheaper model for this task type. ModelRouter can guide you.'],
    [b.securitySafety, 'A PolicyEngine rule was triggered. Review the Context Inspector for flagged files.'],
    [b.modelSelection, 'Accept the recommended model — it is calibrated for this task type.'],
  ];
  const [, tip] = dims.reduce((worst, curr) => (curr[0] < worst[0] ? curr : worst));
  return tip;
}

// ── Main export ───────────────────────────────────────────────────────────────
export interface EfficiencyScoreInput {
  /** Task success percent 0–100. Use 70 as default when TaskSuccessMonitor is pending. */
  taskSuccessPct:    number;
  /** Token reduction percent 0–100 from CostIntelligence. */
  tokenReductionPct: number;
  /** Letter grade from CostIntelligence ('A+' / 'A' / 'B' / 'C' / 'D'). */
  costGrade:         string;
  /** True when SecurityScanner.secure === true. */
  securityPassed:    boolean;
  /** True when developer accepted the ModelRouter recommendation. */
  modelFit:          boolean;
}

export function computeEfficiencyScore(input: EfficiencyScoreInput): EfficiencyScoreResult {
  const breakdown: EfficiencyBreakdown = {
    taskSuccess:    Math.max(0, Math.min(100, input.taskSuccessPct)),
    contextQuality: tokenReductionToScore(input.tokenReductionPct),
    costEfficiency: costGradeToScore(input.costGrade),
    securitySafety: input.securityPassed ? 100 : 20,
    modelSelection: input.modelFit       ? 100 : 55,
  };

  const score = Math.round(
    breakdown.taskSuccess    * 0.35 +
    breakdown.contextQuality * 0.25 +
    breakdown.costEfficiency * 0.20 +
    breakdown.securitySafety * 0.10 +
    breakdown.modelSelection * 0.10,
  );

  return {
    score,
    grade: toGrade(score),
    breakdown,
    tip: worstDimensionTip(breakdown),
  };
}
