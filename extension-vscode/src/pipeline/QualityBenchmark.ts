/**
 * pipeline/QualityBenchmark.ts
 * ─────────────────────────────
 * Context Compression Quality & degradation Benchmarking
 *
 * Simulates semantic degradation of LLM responses based on L0-L4 context compression levels.
 * Recommends optimal compression offsets depending on intent type.
 */
import type { CompressionLevel } from './ContextCompressor';

export interface QualityBenchmarkResult {
  compressionLevel: CompressionLevel;
  semanticPreservationPercent: number; // 0-100
  accuracyRiskGrade: 'low' | 'medium' | 'high';
  recommendation: string;
}

export class QualityBenchmark {
  /**
   * Benchmarks accuracy degradation relative to compression tier and intent complexity.
   */
  evaluate(level: CompressionLevel, intentType: string): QualityBenchmarkResult {
    let preservation = 100;
    let risk: 'low' | 'medium' | 'high' = 'low';
    let recommendation = 'Safe to use.';

    switch (level) {
      case 0:
        preservation = 100;
        risk = 'low';
        recommendation = 'Maximum informational depth preserved. Best for complex logic.';
        break;
      case 1:
        preservation = 96;
        risk = 'low';
        recommendation = 'Boilerplate comments removed. Minimal accuracy risk.';
        break;
      case 2:
        preservation = 78;
        risk = 'medium';
        recommendation = 'Implementation details removed. Recommended for high-level structure only.';
        break;
      case 3:
        preservation = 45;
        risk = 'high';
        recommendation = 'Dependencies only. Warning: model may lose function-level context.';
        break;
      case 4:
        preservation = 18;
        risk = 'high';
        recommendation = 'Architecture mapping only. High risk of informational loss for code edits.';
        break;
    }

    // Adjust based on intent type requirements
    if (intentType === 'BUG_FIX' && level > 1) {
      preservation -= 10;
      risk = 'high';
      recommendation = 'Bug fixes require fine-grained lines. L2+ compression is risky.';
    } else if (intentType === 'DOCUMENTATION' && level >= 2) {
      preservation += 5; // docs can be generated with high-level signatures
      risk = 'medium';
    }

    return {
      compressionLevel: level,
      semanticPreservationPercent: Math.max(5, preservation),
      accuracyRiskGrade: risk,
      recommendation,
    };
  }
}

/** Singleton */
export const qualityBenchmark = new QualityBenchmark();
