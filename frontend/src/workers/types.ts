/**
 * STEP 1 — Shared typed contracts across the worker boundary.
 * No functions, no class instances — plain JSON only.
 */

// ── Diff types ───────────────────────────────────────────────────────────────

export type DiffGranularity = 'word' | 'char';

export type DiffInput = {
  original: string;
  optimized: string;
  options?: {
    granularity: DiffGranularity;
  };
};

export type DiffHunk = {
  type: 'add' | 'del' | 'same';
  value: string;
  count: number; // token/char count
};

export type DiffOutput = {
  tokensRemoved: number;
  tokensAdded: number;
  charsBefore: number;
  charsAfter: number;
  reductionPct: number;
  hunks: DiffHunk[];
  computeMs: number; // instrumentation
};

// ── Grid types ───────────────────────────────────────────────────────────────

export type SortDir = 'asc' | 'desc';

export type SortConfig = {
  key: string;
  dir: SortDir;
};

export type FilterConfig = {
  globalFilter?: string;
  columnFilters?: Record<string, string | number | boolean>;
};

// Strict row type — all enriched history items
export type GridRow = {
  id: string | number;
  raw_prompt?: string;
  best_prompt?: string;
  created_at?: string;
  _enriched?: {
    raw?: number;
    opt?: number;
    reduction?: number | null;
    costSaved?: number | null;
    retries?: number;
    score?: number | null;
  };
  [key: string]: unknown; // allow extra fields for flexibility
};

export type GridQuery = {
  rows: GridRow[];
  sort?: SortConfig;
  filters?: FilterConfig;
  page?: number;
  pageSize?: number;
};

export type GridResult = {
  rows: GridRow[];
  total: number;
  filteredTotal: number;
  computeMs: number; // instrumentation
};

// ── Performance measurement ──────────────────────────────────────────────────

export type PerfMark = {
  taskId: string;
  durationMs: number;
  workerUsed: boolean;
  inputSize: number; // chars for diff, rows for grid
};
