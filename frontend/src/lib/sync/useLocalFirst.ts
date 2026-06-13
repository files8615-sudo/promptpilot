/**
 * STEP 4 — Local-First Hooks
 * Bridges IndexedDB ↔ React Query ↔ Zustand.
 * All writes are optimistic: local first, then synced to server.
 */
import { useEffect, useState, useCallback } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useLiveQuery } from 'dexie-react-hooks';
import { useFeatureFlag } from '../featureFlags';
import {
  db, upsertPrompt, enqueueMutation, generateLocalId, now,
} from '../db/db';
import { onSyncEvent, triggerManualSync } from '../sync/syncEngine';
import type { PromptRecord, ResultRecord, SyncStatus } from '../db/schemas';
import type { SyncEvent } from '../sync/syncEngine';

// Re-export for convenience
export type { SyncStatus };

// ── useLocalFirstEnabled ──────────────────────────────────────────────────────

export function useLocalFirstEnabled(): boolean {
  return useFeatureFlag('LOCAL_FIRST');
}

// ── useLocalPrompts ───────────────────────────────────────────────────────────
// Live query: auto-updates component when DB changes

export function useLocalPrompts(): PromptRecord[] {
  return useLiveQuery(
    () => db.prompts.orderBy('updatedAt').reverse().toArray(),
    [],
    []
  ) ?? [];
}

// ── useLocalResults ───────────────────────────────────────────────────────────

export function useLocalResults(promptId?: string): ResultRecord[] {
  return useLiveQuery(
    () => promptId
      ? db.results.where('promptId').equals(promptId).reverse().sortBy('createdAt')
      : db.results.orderBy('createdAt').reverse().toArray(),
    [promptId],
    []
  ) ?? [];
}

// ── useSyncState ──────────────────────────────────────────────────────────────
// Listens to sync events → drives UX indicators

type SyncUIState = {
  isOnline: boolean;
  isSyncing: boolean;
  lastSyncedAt: number | null;
  pendingCount: number;
  failedCount: number;
};

export function useSyncState(): SyncUIState {
  const [isSyncing, setIsSyncing] = useState(false);
  const [isOnline, setIsOnline] = useState(navigator.onLine);
  const [lastSyncedAt, setLastSyncedAt] = useState<number | null>(null);

  const pendingCount = useLiveQuery(
    () => db.mutations.where('status').equals('pending').count(),
    [],
    0
  ) ?? 0;

  const failedCount = useLiveQuery(
    () => db.mutations.where('status').equals('failed').count(),
    [],
    0
  ) ?? 0;

  useEffect(() => {
    const handleOnline = () => setIsOnline(true);
    const handleOffline = () => setIsOnline(false);
    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);
    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, []);

  useEffect(() => {
    return onSyncEvent((event: SyncEvent) => {
      if (event.type === 'SYNC_START') setIsSyncing(true);
      if (event.type === 'SYNC_COMPLETE' || event.type === 'SYNC_PAUSE') {
        setIsSyncing(false);
        if (event.type === 'SYNC_COMPLETE') setLastSyncedAt(now());
      }
    });
  }, []);

  return { isOnline, isSyncing, lastSyncedAt, pendingCount, failedCount };
}

// ── useSaveResult ─────────────────────────────────────────────────────────────
// Called after analysis API returns — writes result to IndexedDB

export function useSaveResult() {
  const localFirst = useLocalFirstEnabled();
  const queryClient = useQueryClient();

  return useCallback(async (serverResult: Record<string, unknown>) => {
    if (!localFirst) return;

    const id = String(serverResult.id ?? generateLocalId('res'));
    const promptId = String(serverResult.prompt_id ?? serverResult.id ?? generateLocalId('p'));
    const ts = now();

    const record: ResultRecord = {
      id,
      promptId,
      rawPrompt: String(serverResult.raw_prompt ?? ''),
      bestPrompt: String(serverResult.best_prompt ?? ''),
      diff: serverResult.compression_report as object,
      metrics: {
        cost_estimate: serverResult.cost_estimate,
        roi_audit: serverResult.roi_audit,
        ai_evaluation: serverResult.ai_evaluation,
      },
      analysis: serverResult.analysis,
      roiAudit: serverResult.roi_audit,
      createdAt: ts,
      serverCreatedAt: serverResult.created_at ? new Date(String(serverResult.created_at)).getTime() : ts,
      status: 'synced',
    };

    await db.results.put(record);

    // Also upsert the prompt record with the full result attached
    await upsertPrompt({
      id: promptId,
      content: String(serverResult.raw_prompt ?? ''),
      analysisResult: serverResult,
      status: 'synced',
      syncedAt: ts,
    });

    // Invalidate React Query cache so live queries refetch
    queryClient.invalidateQueries({ queryKey: ['history'] });
  }, [localFirst, queryClient]);
}

// ── useOptimisticSavePrompt ───────────────────────────────────────────────────
// Step 1: write-through local first, then enqueue sync

export function useOptimisticSavePrompt() {
  const localFirst = useLocalFirstEnabled();

  return useCallback(async (content: string, existingId?: string): Promise<string> => {
    if (!localFirst) return existingId ?? generateLocalId('p');

    const promptId = existingId ?? generateLocalId('p');

    // 1. Write immediately to IndexedDB
    await upsertPrompt({
      id: promptId,
      content,
      status: 'local',
    });

    // 2. Enqueue mutation for background sync
    await enqueueMutation(existingId ? 'UPDATE_PROMPT' : 'CREATE_PROMPT', {
      promptId,
      content,
    });

    // 3. Kick sync (non-blocking)
    triggerManualSync();

    return promptId;
  }, [localFirst]);
}

// ── useRetryFailedMutations ───────────────────────────────────────────────────

export function useRetryFailedMutations() {
  return useCallback(async () => {
    // Reset all failed mutations back to pending
    await db.mutations
      .where('status').equals('failed')
      .modify({ status: 'pending', retryCount: 0, errorMessage: undefined });
    triggerManualSync();
  }, []);
}

// ── useHydrateFromDB ──────────────────────────────────────────────────────────
// STEP 4: Seed React Query cache from IndexedDB on mount (offline hydration)

export function useHydrateFromDB() {
  const localFirst = useLocalFirstEnabled();
  const queryClient = useQueryClient();
  const [hydrated, setHydrated] = useState(false);

  useEffect(() => {
    if (!localFirst || hydrated) return;

    (async () => {
      const [results, prompts] = await Promise.all([
        db.results.orderBy('createdAt').reverse().limit(50).toArray(),
        db.prompts.orderBy('updatedAt').reverse().limit(50).toArray(),
      ]);

      // Hydrate React Query cache with local data
      queryClient.setQueryData(['local-history'], results);
      queryClient.setQueryData(['local-prompts'], prompts);

      setHydrated(true);
    })();
  }, [localFirst, queryClient, hydrated]);

  return hydrated;
}
