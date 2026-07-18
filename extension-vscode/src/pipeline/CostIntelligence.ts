/**
 * pipeline/CostIntelligence.ts
 * ──────────────────────────────
 * Token estimation and cost intelligence engine.
 * Shows before/after savings with latency and quality confidence estimates.
 *
 * Token counting: GPT-4 BPE approximation (~4 chars/token).
 * No WASM or native dependencies — runs entirely in the extension.
 *
 * Cost table kept in sync with store.ts PRICING_MODELS.
 */
import type { PricingModelKey } from '../store';

export interface CostBreakdown {
  inputTokens: number;
  outputTokensEstimate: number;
  totalTokens: number;
  costUsd: number;
  latencyEstimateMs: number;
}

export interface CostIntelligenceResult {
  original: CostBreakdown;
  optimized: CostBreakdown;
  savings: {
    tokensAbsolute: number;
    tokenPercent: number;
    costUsd: number;
    costPercent: number;
    latencyMs: number;
  };
  model: PricingModelKey;
  qualityConfidence: number;   // 0-100
  grade: 'A+' | 'A' | 'B' | 'C' | 'D';
  confidenceInterval: [number, number];  // e.g. [0.65, 0.85]
}

// ── Provider cost table (per 1K tokens, input/output) ──────────────────────
// Keep in sync with store.ts PRICING_MODELS

const PROVIDER_COSTS: Record<PricingModelKey, { inputPer1K: number; outputPer1K: number; avgLatencyPerTokenMs: number }> = {
  'groq-llama-3-8b':  { inputPer1K: 0.00005,  outputPer1K: 0.00008,  avgLatencyPerTokenMs: 1.5  },
  'groq-llama-3':     { inputPer1K: 0.00059,  outputPer1K: 0.00079,  avgLatencyPerTokenMs: 2.0  },
  'gemini-flash':     { inputPer1K: 0.000075, outputPer1K: 0.0003,   avgLatencyPerTokenMs: 1.8  },
  'claude-haiku':     { inputPer1K: 0.00025,  outputPer1K: 0.00125,  avgLatencyPerTokenMs: 2.5  },
  'claude-sonnet':    { inputPer1K: 0.003,    outputPer1K: 0.015,    avgLatencyPerTokenMs: 4.0  },
  'gpt-4o-mini':      { inputPer1K: 0.00015,  outputPer1K: 0.0006,   avgLatencyPerTokenMs: 2.2  },
  'gpt-4o':           { inputPer1K: 0.005,    outputPer1K: 0.015,    avgLatencyPerTokenMs: 5.0  },
};

// Output token heuristics by intent type
const OUTPUT_TOKEN_MULTIPLIERS: Record<string, number> = {
  BUG_FIX:       0.30,
  FEATURE:       0.60,
  REFACTOR:      0.50,
  DOCUMENTATION: 0.40,
  TESTING:       0.70,
  SECURITY:      0.35,
  PERFORMANCE:   0.40,
  ARCHITECTURE:  0.45,
  DEVOPS:        0.50,
  UNKNOWN:       0.40,
};

export class CostIntelligence {
  /**
   * Estimate cost for original (unoptimized) vs optimized prompt.
   *
   * @param originalContent     Full unoptimized context (concatenated)
   * @param optimizedTokens     Tokens after optimization (from ContextPlan)
   * @param intentType          Used to estimate output size
   * @param model               Target model
   * @param totalRepoTokens     Total workspace tokens (for context)
   */
  estimate(
    totalRepoTokens: number,
    optimizedInputTokens: number,
    intentType: string,
    model: PricingModelKey,
    qualityContextCoverage: number = 0.85,  // 0-1: how much of the relevant context is included
  ): CostIntelligenceResult {
    const costs = PROVIDER_COSTS[model] ?? PROVIDER_COSTS['gpt-4o'];
    const outputMult = OUTPUT_TOKEN_MULTIPLIERS[intentType] ?? 0.40;

    // Original: assume all repo files sent (pessimistic baseline)
    const origInput = totalRepoTokens;
    const origOutput = Math.ceil(totalRepoTokens * outputMult);
    const original = this._computeBreakdown(origInput, origOutput, costs);

    // Optimized
    const optInput = optimizedInputTokens;
    const optOutput = Math.ceil(optimizedInputTokens * outputMult);
    const optimized = this._computeBreakdown(optInput, optOutput, costs);

    const tokensSaved = Math.max(0, original.totalTokens - optimized.totalTokens);
    const costSaved = Math.max(0, original.costUsd - optimized.costUsd);
    const latencySaved = Math.max(0, original.latencyEstimateMs - optimized.latencyEstimateMs);

    const tokenPercent = original.totalTokens > 0 ? Math.round((tokensSaved / original.totalTokens) * 100) : 0;
    const costPercent = original.costUsd > 0 ? Math.round((costSaved / original.costUsd) * 100) : 0;

    // Quality confidence: higher coverage → higher confidence
    const qualityConfidence = Math.min(95, Math.round(qualityContextCoverage * 100));

    // Grade based on token efficiency
    const grade = this._computeGrade(tokenPercent, qualityConfidence);

    // Confidence interval: ±15% uncertainty band
    const lo = Math.max(0, costPercent - 15) / 100;
    const hi = Math.min(100, costPercent + 15) / 100;

    return {
      original,
      optimized,
      savings: {
        tokensAbsolute: tokensSaved,
        tokenPercent,
        costUsd: costSaved,
        costPercent,
        latencyMs: latencySaved,
      },
      model,
      qualityConfidence,
      grade,
      confidenceInterval: [lo, hi],
    };
  }

  /** Quick token-count estimate for a string (BPE approximation) */
  estimateTokens(text: string): number {
    // Approximation: 1 token ≈ 4 chars for English code
    // More accurate for code: slightly lower (~3.5 chars/token)
    return Math.ceil(text.length / 3.8);
  }

  private _computeBreakdown(
    inputTokens: number,
    outputTokens: number,
    costs: { inputPer1K: number; outputPer1K: number; avgLatencyPerTokenMs: number },
  ): CostBreakdown {
    const inputCost  = (inputTokens  / 1000) * costs.inputPer1K;
    const outputCost = (outputTokens / 1000) * costs.outputPer1K;
    const latency    = Math.ceil((inputTokens + outputTokens) * costs.avgLatencyPerTokenMs);

    return {
      inputTokens,
      outputTokensEstimate: outputTokens,
      totalTokens: inputTokens + outputTokens,
      costUsd: inputCost + outputCost,
      latencyEstimateMs: latency,
    };
  }

  private _computeGrade(tokenPercent: number, qualityConfidence: number): 'A+' | 'A' | 'B' | 'C' | 'D' {
    const composite = tokenPercent * 0.6 + qualityConfidence * 0.4;
    if (composite >= 88) { return 'A+'; }
    if (composite >= 75) { return 'A'; }
    if (composite >= 60) { return 'B'; }
    if (composite >= 45) { return 'C'; }
    return 'D';
  }
}

/** Singleton */
export const costIntelligence = new CostIntelligence();
