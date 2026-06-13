/**
 * ═══════════════════════════════════════════════════════════
 * STEP 2 — Zod Schemas for Runtime Validation
 * Validates ALL API responses BEFORE they enter the store.
 * ═══════════════════════════════════════════════════════════
 */
import { z } from 'zod';

// ── Scorecard ───────────────────────────────────────────

export const ScorecardSchema = z.object({
  name: z.string().default(''),
  total_score: z.number().min(0).max(10).default(0),
  summary: z.string().default(''),
  details: z.record(z.unknown()).optional(),
});

// ── Prompt Analysis ─────────────────────────────────────

export const PromptAnalysisSchema = z.object({
  task_type: z.string().default('unknown'),
  domain: z.string().default('general'),
  tone: z.string().default('neutral'),
  scorecards: z.array(ScorecardSchema).default([]),
  clarifying_questions: z.array(z.string()).default([]),
});

// ── Analysis Result ─────────────────────────────────────

export const AnalysisResultSchema = z.object({
  id: z.union([z.number(), z.string()]).default(() => Date.now()),
  raw_prompt: z.string(),
  best_prompt: z.string(),
  analysis: PromptAnalysisSchema.default({
    task_type: 'unknown',
    domain: 'general',
    tone: 'neutral',
    scorecards: [],
    clarifying_questions: [],
  }),
  created_at: z.string().default(() => new Date().toISOString()),
});

// ── User Plan ───────────────────────────────────────────

export const UserPlanSchema = z.object({
  plan: z.enum(['Free', 'Pro', 'Enterprise']).default('Free'),
  is_pro: z.boolean().default(false),
  quota_used: z.number().default(0),
  quota_limit: z.number().default(100),
});

// ── History Item (server format → normalized) ───────────

export const ServerHistoryItemSchema = z.object({
  id: z.union([z.number(), z.string()]),
  raw_prompt: z.string().default(''),
  best_prompt: z.string().default(''),
  task_type: z.string().optional(),
  analysis_domain: z.string().optional(),
  analysis_tone: z.string().optional(),
  scorecards: z.array(ScorecardSchema).optional(),
  clarifying_questions: z.array(z.string()).optional(),
  analysis: PromptAnalysisSchema.optional(),
  created_at: z.string().default(() => new Date().toISOString()),
});

// ── A/B Test ────────────────────────────────────────────

export const ABTestVariantSchema = z.object({
  name: z.string(),
  prompt: z.string(),
});

export const ABTestSchema = z.object({
  id: z.string(),
  name: z.string(),
  variants: z.array(ABTestVariantSchema),
  created_at: z.string(),
  status: z.enum(['active', 'completed', 'paused']).default('active'),
});

// ── Safe parse helper ───────────────────────────────────

/**
 * Validates data against a Zod schema.
 * Returns { success, data, error } — never throws.
 *
 * Usage:
 *   const result = validateResponse(AnalysisResultSchema, apiData);
 *   if (result.success) {
 *     store.setAnalysisResult(result.data);
 *   } else {
 *     captureValidationError('AnalysisResult', result.error);
 *   }
 */
export function validateResponse<T>(
  schema: z.ZodSchema<T>,
  data: unknown
): { success: true; data: T } | { success: false; error: z.ZodError } {
  const result = schema.safeParse(data);
  if (result.success) {
    return { success: true, data: result.data };
  }
  // Log validation failure for observability
  console.error(
    '[Zod] Validation failed:',
    result.error.flatten().fieldErrors
  );
  return { success: false, error: result.error };
}

/**
 * Normalizes a server history item into the frontend HistoryItem shape.
 */
export function normalizeHistoryItem(raw: z.infer<typeof ServerHistoryItemSchema>) {
  return {
    id: raw.id,
    raw_prompt: raw.raw_prompt,
    best_prompt: raw.best_prompt,
    analysis: {
      task_type: raw.task_type || raw.analysis?.task_type || 'unknown',
      domain: raw.analysis_domain || raw.analysis?.domain || 'general',
      tone: raw.analysis_tone || raw.analysis?.tone || 'neutral',
      scorecards: raw.scorecards || raw.analysis?.scorecards || [],
      clarifying_questions:
        raw.clarifying_questions || raw.analysis?.clarifying_questions || [],
    },
    created_at: raw.created_at,
  };
}
