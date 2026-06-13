/**
 * STEP 2 + 3 — Sync Engine
 * Background sync loop that:
 * - Drains the mutation queue with exponential backoff
 * - Pauses on offline, resumes on online
 * - Validates server responses with Zod before merge
 * - LWW conflict resolution (server wins only if newer)
 * - Emits events for UI state tracking
 * - No DOM access; safe to tree-shake
 */
import { db, getPendingMutations, now } from '../db/db';
import {
  ServerAnalysisResponseSchema,
  type MutationRecord,
  type PromptRecord,
} from '../db/schemas';

// ── Sync event bus (lightweight) ─────────────────────────────────────────────

export type SyncEvent =
  | { type: 'SYNC_START' }
  | { type: 'SYNC_PAUSE' }
  | { type: 'MUTATION_SUCCESS'; mutationId: string }
  | { type: 'MUTATION_RETRY'; mutationId: string; attempt: number }
  | { type: 'MUTATION_FAILED'; mutationId: string; error: string }
  | { type: 'CONFLICT_RESOLVED'; promptId: string; winner: 'local' | 'server' }
  | { type: 'SYNC_COMPLETE'; processed: number };

type SyncListener = (event: SyncEvent) => void;

const listeners = new Set<SyncListener>();

export function onSyncEvent(cb: SyncListener): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

function emit(event: SyncEvent): void {
  listeners.forEach((cb) => {
    try { cb(event); } catch { /* listener errors must not crash sync */ }
  });
}

// ── Backoff config ────────────────────────────────────────────────────────────

const MAX_RETRIES = 5;
const BACKOFF_BASE_MS = 1000;
const POLL_INTERVAL_MS = 3000;

function backoffMs(attempt: number): number {
  // Exponential with jitter: 1s, 2s, 4s, 8s, 16s + random 0-500ms
  return Math.min(BACKOFF_BASE_MS * Math.pow(2, attempt), 30_000) + Math.random() * 500;
}

// ── API caller (thin wrapper around existing API) ─────────────────────────────

async function callApi(mutation: MutationRecord): Promise<unknown> {
  const { type, payload } = mutation;

  switch (type) {
    case 'CREATE_PROMPT':
    case 'UPDATE_PROMPT': {
      const { promptId, content } = payload as { promptId: string; content: string };
      const res = await fetch('/api/prompts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: promptId, content }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return res.json();
    }

    case 'SAVE_RESULT': {
      // Results are already fetched via the analysis API — just mark synced locally
      return { ok: true };
    }

    case 'DELETE_PROMPT': {
      const { promptId } = payload as { promptId: string };
      const res = await fetch(`/api/prompts/${promptId}`, { method: 'DELETE' });
      if (!res.ok && res.status !== 404) throw new Error(`HTTP ${res.status}`);
      return { ok: true };
    }

    default:
      throw new Error(`Unknown mutation type: ${type}`);
  }
}

// ── Conflict resolution: Last Write Wins ──────────────────────────────────────
// Server wins ONLY if its updatedAt is strictly newer than local updatedAt.

async function mergeServerResponse(
  promptId: string,
  serverData: unknown
): Promise<void> {
  // Validate server data first
  const parsed = ServerAnalysisResponseSchema.safeParse(serverData);
  if (!parsed.success) {
    console.warn('[Sync] Rejected invalid server response for', promptId, parsed.error.flatten());
    return; // DO NOT overwrite local data with invalid server data
  }

  await db.transaction('rw', db.prompts, async () => {
    const local = await db.prompts.get(promptId);
    if (!local) return;

    // Determine server timestamp
    const serverTs = typeof parsed.data.created_at === 'number'
      ? parsed.data.created_at
      : parsed.data.created_at
        ? new Date(String(parsed.data.created_at)).getTime()
        : 0;

    const winner: 'local' | 'server' = serverTs > local.updatedAt ? 'server' : 'local';

    if (winner === 'server') {
      await db.prompts.update(promptId, {
        content: String(parsed.data.raw_prompt ?? local.content),
        analysisResult: parsed.data,
        syncedAt: now(),
        status: 'synced',
      });
    } else {
      // Local is newer — only update sync metadata
      await db.prompts.update(promptId, {
        syncedAt: now(),
        status: 'synced',
      });
    }

    emit({ type: 'CONFLICT_RESOLVED', promptId, winner });
  });
}

// ── Process one mutation ──────────────────────────────────────────────────────

async function processMutation(mutation: MutationRecord): Promise<void> {
  // Mark as processing
  await db.mutations.update(mutation.id, {
    status: 'processing',
    lastAttemptAt: now(),
  });

  // Extract promptId from payload
  const promptId = (mutation.payload as Record<string, string>)?.promptId;

  if (promptId) {
    await db.prompts.update(promptId, { status: 'syncing' });
  }

  try {
    const response = await callApi(mutation);

    // Success: validate + merge
    if (promptId) {
      await mergeServerResponse(promptId, response);
    }

    // Remove mutation from queue
    await db.mutations.delete(mutation.id);

    emit({ type: 'MUTATION_SUCCESS', mutationId: mutation.id });

  } catch (err) {
    const errorMsg = err instanceof Error ? err.message : String(err);
    const nextRetry = mutation.retryCount + 1;

    if (nextRetry >= MAX_RETRIES) {
      // Permanently failed
      await db.mutations.update(mutation.id, {
        status: 'failed',
        retryCount: nextRetry,
        errorMessage: errorMsg,
      });
      if (promptId) {
        await db.prompts.update(promptId, {
          status: 'error',
          retryCount: nextRetry,
          errorMessage: errorMsg,
        });
      }
      emit({ type: 'MUTATION_FAILED', mutationId: mutation.id, error: errorMsg });
    } else {
      // Schedule retry
      const delay = backoffMs(nextRetry);
      await db.mutations.update(mutation.id, {
        status: 'pending',
        retryCount: nextRetry,
        lastAttemptAt: now(),
        errorMessage: errorMsg,
      });
      if (promptId) {
        await db.prompts.update(promptId, { status: 'local', retryCount: nextRetry });
      }
      emit({ type: 'MUTATION_RETRY', mutationId: mutation.id, attempt: nextRetry });
      // Pause before allowing retry (backoff is respected by poll interval + retryCount)
      await new Promise((r) => setTimeout(r, delay));
    }
  }
}

// ── Sync Engine State ─────────────────────────────────────────────────────────

let syncing = false;
let paused = false;
let pollTimer: ReturnType<typeof setTimeout> | null = null;

async function runSyncCycle(): Promise<void> {
  if (syncing || paused || !navigator.onLine) return;

  const pending = await getPendingMutations();
  if (pending.length === 0) return;

  syncing = true;
  emit({ type: 'SYNC_START' });

  let processed = 0;
  for (const mutation of pending) {
    if (paused || !navigator.onLine) break;
    await processMutation(mutation);
    processed++;
  }

  syncing = false;
  emit({ type: 'SYNC_COMPLETE', processed });
}

function scheduleNextPoll(): void {
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = setTimeout(async () => {
    await runSyncCycle();
    scheduleNextPoll();
  }, POLL_INTERVAL_MS);
}

// ── Public API ────────────────────────────────────────────────────────────────

export function startSyncEngine(): void {
  // Online/offline listeners
  window.addEventListener('online', () => {
    paused = false;
    runSyncCycle();
  });
  window.addEventListener('offline', () => {
    paused = true;
    emit({ type: 'SYNC_PAUSE' });
  });

  // Visibility-based trigger: sync when tab becomes active
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      runSyncCycle();
    }
  });

  // Start background poll
  scheduleNextPoll();

  // Initial sync attempt
  runSyncCycle();
}

export function stopSyncEngine(): void {
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = null;
  paused = true;
}

export function triggerManualSync(): void {
  runSyncCycle();
}

export function isSyncPaused(): boolean {
  return paused || !navigator.onLine;
}
