/**
 * STEP 7 — useGridWorker
 * Offloads DataGrid sort + filter to a Web Worker.
 * Falls back to local computation if WORKER_GRID is off or fails.
 */
import { useCallback } from 'react';
import { useFeatureFlag } from '../featureFlags';
import { useWorkerTask, useDebouncedValue } from './useWorkerTask';
import { createWorker, isWorkerAvailable } from './createWorker';
import { recordPerfMark } from './perfInstrumentation';
import type { GridQuery, GridResult, GridRow, SortConfig, FilterConfig } from '../../workers/types';
import type { GridWorkerAPI } from '../../workers/gridWorker';

// ── Main-thread fallback ──────────────────────────────────────────────────────

function localQuery(q: GridQuery): GridResult {
  const start = performance.now();
  let rows = [...q.rows];

  // Global filter
  const globalFilter = q.filters?.globalFilter?.toLowerCase().trim();
  if (globalFilter) {
    rows = rows.filter((r) =>
      String(r.raw_prompt ?? '').toLowerCase().includes(globalFilter) ||
      String(r.best_prompt ?? '').toLowerCase().includes(globalFilter)
    );
  }

  // Sort
  if (q.sort) {
    const { key, dir } = q.sort;
    const multi = dir === 'asc' ? 1 : -1;
    rows.sort((a, b) => {
      const av = getVal(a, key);
      const bv = getVal(b, key);
      if (av === bv) return 0;
      return av > bv ? multi : -multi;
    });
  }

  const filteredTotal = rows.length;

  // Pagination
  if (q.page != null && q.pageSize != null) {
    rows = rows.slice(q.page * q.pageSize, (q.page + 1) * q.pageSize);
  }

  return { rows, total: q.rows.length, filteredTotal, computeMs: performance.now() - start };
}

function getVal(row: GridRow, key: string): string | number {
  const parts = key.split('.');
  let cur: unknown = row;
  for (const p of parts) {
    if (cur == null || typeof cur !== 'object') return '';
    cur = (cur as Record<string, unknown>)[p];
  }
  if (cur == null) return '';
  return typeof cur === 'number' ? cur : String(cur).toLowerCase();
}

// ── Worker singleton ──────────────────────────────────────────────────────────

let workerApiRef: GridWorkerAPI | null = null;

async function getGridWorkerApi(): Promise<GridWorkerAPI> {
  if (!workerApiRef) {
    const handle = createWorker<GridWorkerAPI>(
      () => new Worker(new URL('../../workers/gridWorker.ts', import.meta.url), { type: 'module' }),
      'grid-worker'
    );
    workerApiRef = handle.api;
    await handle.api.ping();
  }
  return workerApiRef;
}

// ── Hook ──────────────────────────────────────────────────────────────────────

export type UseGridWorkerResult = {
  rows: GridRow[];
  total: number;
  filteredTotal: number;
  loading: boolean;
  workerUsed: boolean;
  computeMs: number;
};

export function useGridWorker(
  allRows: GridRow[],
  sort?: SortConfig,
  filters?: FilterConfig,
  page = 0,
  pageSize = 10
): UseGridWorkerResult {
  const workerEnabled = useFeatureFlag('WORKER_GRID');
  const available = isWorkerAvailable();
  const useWorker = workerEnabled && available;

  // Debounce global filter to avoid hammering worker on keystrokes
  const debouncedFilter = useDebouncedValue(filters?.globalFilter ?? '', 120);

  const query: GridQuery = {
    rows: allRows,
    sort,
    filters: filters ? { ...filters, globalFilter: debouncedFilter } : undefined,
    page,
    pageSize,
  };

  const runFn = useCallback(async (q: GridQuery): Promise<GridResult> => {
    const api = await getGridWorkerApi();
    return api.query(q);
  }, []);

  const { result, loading, error, perfMark } = useWorkerTask<GridQuery, GridResult>(
    runFn,
    useWorker ? query : null,
    {
      enabled: useWorker,
      timeoutMs: 3000,
      taskId: 'grid',
      inputSize: allRows.length,
    }
  );

  // Log perf
  if (perfMark) {
    recordPerfMark(perfMark);
  }

  // Fallback: run synchronously on main thread
  const fallback = !useWorker || (error && !result)
    ? localQuery(query)
    : null;

  const resolved = result ?? fallback;

  return {
    rows: resolved?.rows ?? allRows.slice(page * pageSize, (page + 1) * pageSize),
    total: resolved?.total ?? allRows.length,
    filteredTotal: resolved?.filteredTotal ?? allRows.length,
    loading: useWorker ? loading : false,
    workerUsed: useWorker && !error,
    computeMs: resolved?.computeMs ?? 0,
  };
}
