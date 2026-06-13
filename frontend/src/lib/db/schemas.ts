/**
 * STEP 1 — Zod schemas for every table record.
 * Validates ALL server responses before they touch local data.
 * Prevents corrupt or partial server state from overwriting good local data.
 */
import { z } from 'zod';

// ── Prompt ───────────────────────────────────────────────────────────────────

export const SyncStatusSchema = z.enum(['local', 'syncing', 'synced', 'error']);
export type SyncStatus = z.infer<typeof SyncStatusSchema>;

export const PromptRecordSchema = z.object({
  id: z.string(),
  content: z.string(),
  analysisResult: z.unknown().nullable().optional(), // full server result blob
  createdAt: z.number(),
  updatedAt: z.number(),
  syncedAt: z.number().nullable().optional(),
  status: SyncStatusSchema,
  retryCount: z.number().default(0),
  localVersion: z.number().default(1), // monotonically increasing LWW counter
  errorMessage: z.string().optional(),
});
export type PromptRecord = z.infer<typeof PromptRecordSchema>;

// ── Result ───────────────────────────────────────────────────────────────────

export const ResultRecordSchema = z.object({
  id: z.string(),
  promptId: z.string(),
  rawPrompt: z.string().optional(),
  bestPrompt: z.string().optional(),
  diff: z.unknown().optional(),
  metrics: z.record(z.unknown()).optional(),
  analysis: z.unknown().optional(),
  roiAudit: z.unknown().optional(),
  createdAt: z.number(),
  serverCreatedAt: z.number().optional(),
  status: SyncStatusSchema.default('local'),
});
export type ResultRecord = z.infer<typeof ResultRecordSchema>;

// ── Mutation Queue ────────────────────────────────────────────────────────────

export const MutationTypeSchema = z.enum([
  'CREATE_PROMPT',
  'UPDATE_PROMPT',
  'DELETE_PROMPT',
  'SAVE_RESULT',
]);
export type MutationType = z.infer<typeof MutationTypeSchema>;

export const MutationRecordSchema = z.object({
  id: z.string(),
  type: MutationTypeSchema,
  payload: z.unknown(), // serialized, validated at use-site
  createdAt: z.number(),
  retryCount: z.number().default(0),
  lastAttemptAt: z.number().nullable().optional(),
  status: z.enum(['pending', 'processing', 'done', 'failed']).default('pending'),
  errorMessage: z.string().optional(),
});
export type MutationRecord = z.infer<typeof MutationRecordSchema>;

// ── Server response schemas (validate before merge) ──────────────────────────

export const ServerPromptResponseSchema = z.object({
  id: z.string(),
  content: z.string(),
  updatedAt: z.number().or(z.string().transform((s) => new Date(s).getTime())),
  createdAt: z.number().or(z.string().transform((s) => new Date(s).getTime())),
});

export const ServerAnalysisResponseSchema = z.object({
  id: z.string().optional(),
  raw_prompt: z.string().optional(),
  best_prompt: z.string().optional(),
  analysis: z.unknown(),
  scorecards: z.unknown().optional(),
  roi_audit: z.unknown().optional(),
  cost_estimate: z.unknown().optional(),
  created_at: z.string().or(z.number()).optional(),
}).passthrough(); // allow extra fields from server
