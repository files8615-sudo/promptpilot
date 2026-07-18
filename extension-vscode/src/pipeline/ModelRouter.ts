/**
 * pipeline/ModelRouter.ts
 * ────────────────────────
 * Complexity scorer → model recommendation engine.
 *
 * Scores the task complexity on 0.0–1.0 and maps it to the cheapest
 * capable model for that complexity tier. Also explains the recommendation.
 */
import type { IntentManifest } from './IntentEngine';
import type { PricingModelKey } from '../store';

export interface ModelRecommendation {
  recommended: PricingModelKey;
  displayName: string;
  complexityScore: number;    // 0.0 – 1.0
  reasoning: string;
  alternatives: PricingModelKey[];
  estimatedQuality: number;   // 0-100
}

interface ModelTier {
  model: PricingModelKey;
  displayName: string;
  maxComplexity: number;
  quality: number;
}

// Tiers ordered by cost (cheapest first)
const MODEL_TIERS: ModelTier[] = [
  { model: 'groq-llama-3-8b', displayName: 'Groq Llama 3.1 8B',  maxComplexity: 0.20, quality: 60 },
  { model: 'gemini-flash',    displayName: 'Gemini 2.0 Flash',    maxComplexity: 0.35, quality: 72 },
  { model: 'gpt-4o-mini',     displayName: 'GPT-4o Mini',         maxComplexity: 0.50, quality: 78 },
  { model: 'claude-haiku',    displayName: 'Claude Haiku 3.5',    maxComplexity: 0.55, quality: 80 },
  { model: 'groq-llama-3',    displayName: 'Groq Llama 3.3 70B',  maxComplexity: 0.65, quality: 82 },
  { model: 'gpt-4o',          displayName: 'GPT-4o',              maxComplexity: 0.85, quality: 92 },
  { model: 'claude-sonnet',   displayName: 'Claude Sonnet 4.5',   maxComplexity: 1.00, quality: 96 },
];

// Intent type base complexity
const INTENT_COMPLEXITY: Record<string, number> = {
  BUG_FIX:       0.35,
  FEATURE:       0.55,
  REFACTOR:      0.50,
  DOCUMENTATION: 0.25,
  TESTING:       0.40,
  SECURITY:      0.70,
  PERFORMANCE:   0.60,
  ARCHITECTURE:  0.80,
  DEVOPS:        0.45,
  UNKNOWN:       0.40,
};

export class ModelRouter {
  recommend(
    intent: IntentManifest,
    contextTokens: number,
    userPreference?: PricingModelKey,
  ): ModelRecommendation {
    const complexity = this._scoreComplexity(intent, contextTokens);

    // Find cheapest model that handles this complexity
    let selected = MODEL_TIERS[MODEL_TIERS.length - 1]; // default: most capable
    for (const tier of MODEL_TIERS) {
      if (complexity <= tier.maxComplexity) {
        selected = tier;
        break;
      }
    }

    // If user has a preference and it's capable enough, respect it
    if (userPreference) {
      const preferredTier = MODEL_TIERS.find((t) => t.model === userPreference);
      if (preferredTier && preferredTier.maxComplexity >= complexity) {
        selected = preferredTier;
      }
    }

    const alternatives = MODEL_TIERS
      .filter((t) => t.model !== selected.model && t.maxComplexity >= complexity)
      .slice(0, 2)
      .map((t) => t.model);

    return {
      recommended: selected.model,
      displayName: selected.displayName,
      complexityScore: complexity,
      reasoning: this._buildReasoning(intent, complexity, selected.displayName),
      alternatives,
      estimatedQuality: selected.quality,
    };
  }

  private _scoreComplexity(intent: IntentManifest, contextTokens: number): number {
    let base = INTENT_COMPLEXITY[intent.type] ?? 0.40;

    // Adjust for context size (more context = harder task)
    if (contextTokens > 6000) { base += 0.10; }
    else if (contextTokens > 3000) { base += 0.05; }

    // Adjust for entity count (more moving parts = harder)
    base += Math.min(intent.entities.length * 0.02, 0.08);

    // Adjust for urgency
    if (intent.urgency === 'HIGH') { base += 0.05; }

    // Adjust for constraint count (more constraints = harder)
    base += Math.min(intent.constraints.length * 0.02, 0.06);

    return Math.min(Number(base.toFixed(2)), 1.0);
  }

  private _buildReasoning(intent: IntentManifest, complexity: number, modelName: string): string {
    const parts: string[] = [];
    parts.push(`Complexity score: ${Math.round(complexity * 100)}%`);

    if (intent.type === 'SECURITY') { parts.push('Security tasks require nuanced reasoning'); }
    if (intent.type === 'ARCHITECTURE') { parts.push('Architecture tasks need deep reasoning capabilities'); }
    if (intent.entities.length > 3) { parts.push(`${intent.entities.length} entities involved`); }
    if (intent.urgency === 'HIGH') { parts.push('High urgency flagged'); }
    if (intent.framework) { parts.push(`${intent.framework} framework context`); }

    return `${modelName} recommended — ${parts.join(', ')}.`;
  }
}

/** Singleton */
export const modelRouter = new ModelRouter();
