/**
 * pipeline/TokenSimulator.ts
 * ──────────────────────────
 * Token Simulation & Response Projection Engine
 *
 * Simulates detailed token metrics, latency estimates, and cost outcomes
 * for the target LLM. Users see exactly:
 *   Original ➔ Compressed ➔ Predicted Input/Output ➔ Latency ➔ Cost.
 */
import type { PricingModelKey } from '../store';

export interface TokenSimulationResult {
  originalTokens: number;
  compressedTokens: number;
  predictedInputTokens: number;
  predictedOutputTokens: number;
  predictedLatencySeconds: number;
  predictedCostUsd: number;
  confidencePercent: number;
}

// Latency models (tokens/sec) & Pricing (per 1K tokens)
// Sync with cost services
const MODEL_PROFILES: Record<PricingModelKey, { inputRate: number; outputRate: number; speedTokensPerSec: number }> = {
  'groq-llama-3-8b':  { inputRate: 0.00005,  outputRate: 0.00008,  speedTokensPerSec: 250 },
  'groq-llama-3':     { inputRate: 0.00059,  outputRate: 0.00079,  speedTokensPerSec: 150 },
  'gemini-flash':     { inputRate: 0.000075, outputRate: 0.0003,   speedTokensPerSec: 180 },
  'claude-haiku':     { inputRate: 0.00025,  outputRate: 0.00125,  speedTokensPerSec: 120 },
  'claude-sonnet':    { inputRate: 0.003,    outputRate: 0.015,    speedTokensPerSec: 75  },
  'gpt-4o-mini':      { inputRate: 0.00015,  outputRate: 0.0006,   speedTokensPerSec: 100 },
  'gpt-4o':           { inputRate: 0.005,    outputRate: 0.015,    speedTokensPerSec: 60  },
};

export class TokenSimulator {
  simulate(
    originalTokens: number,
    compressedTokens: number,
    intentType: string,
    modelKey: PricingModelKey,
    qualityConfidence: number,
  ): TokenSimulationResult {
    const profile = MODEL_PROFILES[modelKey] ?? MODEL_PROFILES['gpt-4o'];

    // 1. Predict input tokens (matches compressed size + small prompt wrapper overhead)
    const predictedInput = compressedTokens + 150;

    // 2. Predict output tokens based on intent type
    let outputMultiplier = 0.40;
    switch (intentType) {
      case 'BUG_FIX':      outputMultiplier = 0.25; break;
      case 'FEATURE':      outputMultiplier = 0.55; break;
      case 'REFACTOR':     outputMultiplier = 0.45; break;
      case 'DOCUMENTATION':outputMultiplier = 0.35; break;
      case 'TESTING':      outputMultiplier = 0.50; break;
      case 'SECURITY':     outputMultiplier = 0.30; break;
      case 'PERFORMANCE':  outputMultiplier = 0.35; break;
      case 'ARCHITECTURE': outputMultiplier = 0.40; break;
      case 'DEVOPS':       outputMultiplier = 0.40; break;
    }
    const predictedOutput = Math.max(150, Math.ceil(predictedInput * outputMultiplier));

    // 3. Latency simulation: speed + network overhead (approx 1.2s base)
    const latencySec = (predictedOutput / profile.speedTokensPerSec) + 1.2;

    // 4. Cost simulation
    const costUsd = ((predictedInput / 1000) * profile.inputRate) +
                    ((predictedOutput / 1000) * profile.outputRate);

    return {
      originalTokens,
      compressedTokens,
      predictedInputTokens: predictedInput,
      predictedOutputTokens: predictedOutput,
      predictedLatencySeconds: Number(latencySec.toFixed(1)),
      predictedCostUsd: Number(costUsd.toFixed(4)),
      confidencePercent: qualityConfidence,
    };
  }
}

/** Singleton */
export const tokenSimulator = new TokenSimulator();
