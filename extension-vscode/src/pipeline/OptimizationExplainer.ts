/**
 * pipeline/OptimizationExplainer.ts
 * ───────────────────────────────────
 * Optimization Explainer — Transparent Decision Log
 *
 * Every optimization decision is logged with a human-readable reason.
 * Never a black box.  Output example:
 *
 *   Removed   218 files   — Not related to Authentication domain
 *   Compressed  12 files  — Interfaces only (signatures preserved)
 *   Added        3 files  — Referenced in git diff
 *   Savings    74%        — Estimated $0.23 saved
 */
import { logStructured } from '../utils/logger';
import type { ContextPlan } from './ContextEngine';

export type DecisionAction = 'REMOVED' | 'COMPRESSED' | 'ADDED' | 'SKIPPED';

export interface OptimizationDecision {
  action: DecisionAction;
  count: number;
  reason: string;
  files?: string[];
}

export interface ExplainedOptimization {
  decisions: OptimizationDecision[];
  savingsPercent: number;
  savedTokens: number;
  savedUsd: number;
  humanSummary: string;   // single-paragraph natural-language summary
}

export class OptimizationExplainer {
  explain(
    contextPlan: ContextPlan,
    originalTokens: number,
    optimizedTokens: number,
    savedUsd: number,
    intent: string,
  ): ExplainedOptimization {
    const decisions: OptimizationDecision[] = [];

    const fullFiles        = contextPlan.files.filter(f => f.status === 'FULL');
    const compressedFiles  = contextPlan.files.filter(f => f.status === 'COMPRESSED' || f.status === 'SIGNATURES_ONLY');
    const skippedFiles     = contextPlan.files.filter(f => f.status === 'REFERENCED');

    if (skippedFiles.length > 0) {
      decisions.push({
        action: 'REMOVED',
        count: skippedFiles.length,
        reason: `Not related to "${intent}" — low relevance score`,
        files: skippedFiles.slice(0, 5).map(f => f.node.path),
      });
    }

    if (compressedFiles.length > 0) {
      decisions.push({
        action: 'COMPRESSED',
        count: compressedFiles.length,
        reason: 'Interfaces and exports only — implementation bodies stripped',
        files: compressedFiles.slice(0, 5).map(f => f.node.path),
      });
    }

    if (fullFiles.length > 0) {
      decisions.push({
        action: 'ADDED',
        count: fullFiles.length,
        reason: 'High relevance: matches intent keywords, imports, or git changes',
        files: fullFiles.slice(0, 5).map(f => f.node.path),
      });
    }

    const savingsPercent = originalTokens > 0
      ? Math.round(((originalTokens - optimizedTokens) / originalTokens) * 100)
      : 0;
    const savedTokens = Math.max(0, originalTokens - optimizedTokens);

    const humanSummary =
      `PromptPilot removed ${skippedFiles.length} irrelevant files, ` +
      `compressed ${compressedFiles.length} to signatures, ` +
      `and kept ${fullFiles.length} files at full detail. ` +
      `This reduced your context from ${originalTokens.toLocaleString()} ` +
      `to ${optimizedTokens.toLocaleString()} tokens — ` +
      `saving ${savingsPercent}% and approximately $${savedUsd.toFixed(3)}.`;

    logStructured('info', 'explainer', humanSummary);

    return { decisions, savingsPercent, savedTokens, savedUsd, humanSummary };
  }
}

export const optimizationExplainer = new OptimizationExplainer();
