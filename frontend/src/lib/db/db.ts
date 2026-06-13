/**
 * STEP 1 — Dexie database instance (IndexedDB).
 * Single source of truth for all local-first data.
 * Versioned schema migrations — safe to evolve.
 */
import Dexie, { type Table } from 'dexie';
import type { PromptRecord, ResultRecord, MutationRecord } from './schemas';

export class PromptIntelligenceDB extends Dexie {
  prompts!: Table<PromptRecord, string>;
  results!: Table<ResultRecord, string>;
  mutations!: Table<MutationRecord, string>;

  constructor() {
    super('PromptIntelligenceDB');

    this.version(1).stores({
      // Primary key first, then indexed fields
      prompts:   'id, status, createdAt, updatedAt, localVersion',
      results:   'id, promptId, createdAt, status',
      mutations: 'id, type, status, createdAt, retryCount',
    });
  }
}

// Singleton — one DB connection for the whole app
export const db = new PromptIntelligenceDB();

// ── Helper: generate a local ID ───────────────────────────────────────────────

export function generateLocalId(prefix = 'local'): string {
  return `${prefix}_${Date.now()}_${Math.random().toString(36).slice(2, 9)}`;
}

// ── Helper: now timestamp ─────────────────────────────────────────────────────

export function now(): number {
  return Date.now();
}

// ── Helper: get pending mutations (ordered by creation time) ─────────────────

export async function getPendingMutations(): Promise<MutationRecord[]> {
  return db.mutations
    .where('status')
    .equals('pending')
    .sortBy('createdAt');
}

// ── Helper: upsert prompt (write-through) ────────────────────────────────────

export async function upsertPrompt(
  partial: Partial<PromptRecord> & { id: string }
): Promise<void> {
  await db.transaction('rw', db.prompts, async () => {
    const existing = await db.prompts.get(partial.id);
    await db.prompts.put({
      content: '',
      createdAt: now(),
      updatedAt: now(),
      status: 'local',
      retryCount: 0,
      localVersion: 1,
      ...existing,
      ...partial,
      updatedAt: now(),
      localVersion: (existing?.localVersion ?? 0) + 1,
    });
  });
}

// ── Helper: enqueue a mutation ────────────────────────────────────────────────

export async function enqueueMutation(
  type: MutationRecord['type'],
  payload: unknown
): Promise<string> {
  const id = generateLocalId('mut');
  await db.mutations.add({
    id,
    type,
    payload,
    createdAt: now(),
    retryCount: 0,
    lastAttemptAt: null,
    status: 'pending',
  });
  return id;
}
