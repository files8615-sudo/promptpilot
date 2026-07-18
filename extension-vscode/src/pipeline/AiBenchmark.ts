/**
 * pipeline/AiBenchmark.ts
 * ────────────────────────
 * Multi-Model Performance Benchmark Engine
 *
 * Evaluates pricing, latency, and capabilities across models (Claude, Gemini, GPT, Groq)
 * to output quality/cost recommendations before dispatching prompts.
 */
import type { PricingModelKey } from '../store';

export interface ModelBenchmarkDetails {
  modelKey: PricingModelKey;
  displayName: string;
  estimatedCostUsd: number;
  estimatedLatencySeconds: number;
  qualityScore: number; // 0-100
  grade: 'A+' | 'A' | 'B' | 'C' | 'D';
}

export class AiBenchmark {
  benchmark(inputTokens: number, outputTokens: number): ModelBenchmarkDetails[] {
    const list: ModelBenchmarkDetails[] = [
      {
        modelKey: 'claude-sonnet',
        displayName: 'Claude Sonnet 3.7',
        estimatedCostUsd: ((inputTokens / 1000) * 0.003) + ((outputTokens / 1000) * 0.015),
        estimatedLatencySeconds: Number(((outputTokens / 75) + 1.2).toFixed(1)),
        qualityScore: 96,
        grade: 'A+',
      },
      {
        modelKey: 'gemini-flash',
        displayName: 'Gemini 2.0 Flash',
        estimatedCostUsd: ((inputTokens / 1000) * 0.000075) + ((outputTokens / 1000) * 0.0003),
        estimatedLatencySeconds: Number(((outputTokens / 180) + 1.0).toFixed(1)),
        qualityScore: 72,
        grade: 'B',
      },
      {
        modelKey: 'gpt-4o-mini',
        displayName: 'GPT-4o Mini',
        estimatedCostUsd: ((inputTokens / 1000) * 0.00015) + ((outputTokens / 1000) * 0.0006),
        estimatedLatencySeconds: Number(((outputTokens / 100) + 1.1).toFixed(1)),
        qualityScore: 78,
        grade: 'B',
      },
      {
        modelKey: 'groq-llama-3',
        displayName: 'Groq Llama 3.3 70B',
        estimatedCostUsd: ((inputTokens / 1000) * 0.00059) + ((outputTokens / 1000) * 0.00079),
        estimatedLatencySeconds: Number(((outputTokens / 150) + 0.8).toFixed(1)),
        qualityScore: 82,
        grade: 'A',
      },
    ];

    return list.sort((a, b) => b.qualityScore - a.qualityScore);
  }
}

/** Singleton */
export const aiBenchmark = new AiBenchmark();
