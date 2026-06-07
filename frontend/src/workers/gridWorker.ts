/**
 * STEP 3 — Grid Worker (sort, filter, aggregate)
 * Runs expensive data operations off the main thread.
 * Pure, deterministic, no side effects.
 */
import { expose } from 'comlink';
import type { GridQuery, GridResult, GridRow } from './types';

// ── Deep nested key accessor ─────────────────────────────────────────────────

function getNestedValue(row: GridRow, key: string): unknown {
  const parts = key.split('.');
  let current: unknown = row;
  for (const part of parts) {
    if (current == null || typeof current !== 'object') return undefined;
    current = (current as Record<string, unknown>)[part];
  }
  return current;
}

// ── String coercion for comparison ───────────────────────────────────────────

function toComparable(v: unknown): string | number {
  if (v == null) return '';
  if (typeof v === 'number') return v;
  if (typeof v === 'string') return v.toLowerCase();
  return String(v).toLowerCase();
}

// ── Global text filter ────────────────────────────────────────────────────────

function matchesGlobalFilter(row: GridRow, filter: string): boolean {
  const lower = filter.toLowerCase().trim();
  if (!lower) return true;

  // Check raw_prompt and best_prompt directly (most common search)
  const rawPrompt = String(row.raw_prompt ?? '').toLowerCase();
  const bestPrompt = String(row.best_prompt ?? '').toLowerCase();
  if (rawPrompt.includes(lower) || bestPrompt.includes(lower)) return true;

  // Fallback: stringify enriched values
  const enriched = row._enriched;
  if (enriched) {
    const score = String(enriched.score ?? '');
    if (score.includes(lower)) return true;
  }

  return false;
}

// ── Column filter ─────────────────────────────────────────────────────────────

function matchesColumnFilters(row: GridRow, filters: Record<string, string | number | boolean>): boolean {
  for (const [key, filterVal] of Object.entries(filters)) {
    const rowVal = getNestedValue(row, key);
    if (rowVal == null) return false;
    if (typeof filterVal === 'string') {
      if (!String(rowVal).toLowerCase().includes(filterVal.toLowerCase())) return false;
    } else {
      if (rowVal !== filterVal) return false;
    }
  }
  return true;
}

// ── Stable sort ───────────────────────────────────────────────────────────────

function stableSort(rows: GridRow[], key: string, dir: 'asc' | 'desc'): GridRow[] {
  const multiplier = dir === 'asc' ? 1 : -1;

  // Use index-tagged sort for stability (native sort is stable in V8 but be explicit)
  return rows
    .map((row, idx) => ({ row, idx }))
    .sort(({ row: a, idx: ai }, { row: b, idx: bi }) => {
      const av = toComparable(getNestedValue(a, key));
      const bv = toComparable(getNestedValue(b, key));

      if (av === bv) return ai - bi; // stable: preserve original order
      if (typeof av === 'number' && typeof bv === 'number') {
        return (av - bv) * multiplier;
      }
      return av < bv ? -multiplier : multiplier;
    })
    .map(({ row }) => row);
}

// ── Aggregations (fast pass) ──────────────────────────────────────────────────

function aggregate(rows: GridRow[]) {
  let totalReduction = 0;
  let totalCostSaved = 0;
  let totalRetries = 0;
  let scored = 0;
  let scoreSum = 0;

  for (const row of rows) {
    const e = row._enriched;
    if (!e) continue;
    if (e.reduction != null) totalReduction += e.reduction;
    if (e.costSaved != null) totalCostSaved += e.costSaved;
    if (e.retries != null) totalRetries += e.retries;
    if (e.score != null) { scored++; scoreSum += e.score; }
  }

  return {
    avgReduction: rows.length ? totalReduction / rows.length : 0,
    totalCostSaved,
    totalRetries,
    avgScore: scored ? scoreSum / scored : null,
  };
}

// ── Main query runner ─────────────────────────────────────────────────────────

function runQuery(q: GridQuery): GridResult {
  const start = performance.now();

  let rows = q.rows as GridRow[];

  // 1. Filter
  if (q.filters) {
    const { globalFilter, columnFilters } = q.filters;
    if (globalFilter) {
      rows = rows.filter((r) => matchesGlobalFilter(r, globalFilter));
    }
    if (columnFilters && Object.keys(columnFilters).length > 0) {
      rows = rows.filter((r) => matchesColumnFilters(r, columnFilters as Record<string, string | number | boolean>));
    }
  }

  const filteredTotal = rows.length;

  // 2. Sort
  if (q.sort) {
    rows = stableSort(rows, q.sort.key, q.sort.dir);
  }

  // 3. Pagination (optional)
  let paginatedRows = rows;
  if (q.page != null && q.pageSize != null) {
    const start2 = q.page * q.pageSize;
    paginatedRows = rows.slice(start2, start2 + q.pageSize);
  }

  return {
    rows: paginatedRows,
    total: q.rows.length,
    filteredTotal,
    computeMs: performance.now() - start,
  };
}

// ── Exposed API ───────────────────────────────────────────────────────────────

const api = {
  query(q: GridQuery): GridResult {
    return runQuery(q);
  },

  aggregate(rows: GridRow[]) {
    return aggregate(rows);
  },

  ping(): string {
    return 'pong';
  },
};

export type GridWorkerAPI = typeof api;

expose(api);
