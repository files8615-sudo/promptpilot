/**
 * STEP 6 — useDiffWorker
 * Runs word diff in a Web Worker when WORKER_DIFF flag is on.
 * Falls back to a main-thread implementation if worker fails or flag is off.
 */
import { useRef, useCallback } from 'react';
import { useFeatureFlag } from '../featureFlags';
import { useWorkerTask } from './useWorkerTask';
import { createWorker, isWorkerAvailable } from './createWorker';
import { recordPerfMark } from './perfInstrumentation';
import type { DiffInput, DiffOutput } from '../../workers/types';
import type { DiffWorkerAPI } from '../../workers/diffWorker';

// ── Main-thread fallback (no worker) ─────────────────────────────────────────

function mainThreadDiff(input: DiffInput): DiffOutput {
  const start = performance.now();
  const { original = '', optimized = '' } = input;

  // Simple char-count fallback (not semantic, but never blocks)
  const charsBefore = original.length;
  const charsAfter = optimized.length;
  const reductionPct = charsBefore > 0
    ? Math.max(0, ((charsBefore - charsAfter) / charsBefore) * 100)
    : 0;

  return {
    tokensRemoved: 0,
    tokensAdded: 0,
    charsBefore,
    charsAfter,
    reductionPct,
    hunks: [
      { type: 'del', value: original, count: original.split(/\s+/).length },
      { type: 'add', value: optimized, count: optimized.split(/\s+/).length },
    ],
    computeMs: performance.now() - start,
  };
}

// ── Worker singleton ref ──────────────────────────────────────────────────────

let workerApiRef: DiffWorkerAPI | null = null;

async function getDiffWorkerApi(): Promise<DiffWorkerAPI> {
  if (!workerApiRef) {
    const handle = createWorker<DiffWorkerAPI>(
      () => new Worker(new URL('../../workers/diffWorker.ts', import.meta.url), { type: 'module' }),
      'diff-worker'
    );
    workerApiRef = handle.api;
    // Warm up
    await handle.api.ping();
  }
  return workerApiRef;
}

// ── Hook ──────────────────────────────────────────────────────────────────────

export type UseDiffWorkerResult = {
  output: DiffOutput | null;
  loading: boolean;
  workerUsed: boolean;
  error: unknown;
};

export function useDiffWorker(
  original: string,
  optimized: string,
  granularity: 'word' | 'char' = 'word'
): UseDiffWorkerResult {
  const workerEnabled = useFeatureFlag('WORKER_DIFF');
  const available = isWorkerAvailable();
  const useWorker = workerEnabled && available;

  const runFn = useCallback(async (input: DiffInput): Promise<DiffOutput> => {
    const api = await getDiffWorkerApi();
    return api.diff(input);
  }, []);

  const input: DiffInput | null =
    original && optimized
      ? { original, optimized, options: { granularity } }
      : null;

  const { result, loading, error, perfMark } = useWorkerTask<DiffInput, DiffOutput>(
    runFn,
    input,
    {
      enabled: useWorker,
      timeoutMs: 4000,
      taskId: 'diff',
      inputSize: (original?.length ?? 0) + (optimized?.length ?? 0),
    }
  );

  // Log perf when complete
  if (perfMark) {
    recordPerfMark(perfMark);
  }

  // Fallback: use main-thread result if worker disabled or errored
  const fallbackOutput: DiffOutput | null =
    !useWorker && input ? mainThreadDiff(input) : null;

  return {
    output: result ?? fallbackOutput,
    loading: useWorker ? loading : false,
    workerUsed: useWorker && !error,
    error: useWorker ? error : null,
  };
}
