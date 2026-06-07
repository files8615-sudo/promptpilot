/**
 * STEP 2 — Diff Worker (runs in a separate thread)
 * Pure computation only — NO DOM access, NO imports from React.
 * Uses a simple LCS-based word diff (no external deps needed in worker).
 */
import { expose } from 'comlink';
import type { DiffInput, DiffOutput, DiffHunk } from './types';

// ── Tokenizer ────────────────────────────────────────────────────────────────

function tokenize(text: string, granularity: 'word' | 'char'): string[] {
  if (granularity === 'char') {
    return text.split('');
  }
  // Word-level: split on whitespace boundaries, preserve separators
  return text.split(/(\s+)/);
}

// ── Myers diff algorithm (linear space) ─────────────────────────────────────
// O(n*d) where d = edit distance. Fast enough for 10k tokens.

function myersDiff(a: string[], b: string[]): Array<{ type: 'add' | 'del' | 'same'; value: string }> {
  const n = a.length;
  const m = b.length;
  const max = n + m;

  if (max === 0) return [];

  // Shortcut: identical
  if (a.join('') === b.join('')) {
    return a.map((v) => ({ type: 'same' as const, value: v }));
  }

  const v: number[] = new Array(2 * max + 1).fill(0);
  const trace: number[][] = [];

  outer: for (let d = 0; d <= max; d++) {
    trace.push([...v]);
    for (let k = -d; k <= d; k += 2) {
      let x: number;
      if (k === -d || (k !== d && v[k - 1 + max] < v[k + 1 + max])) {
        x = v[k + 1 + max];
      } else {
        x = v[k - 1 + max] + 1;
      }
      let y = x - k;
      while (x < n && y < m && a[x] === b[y]) {
        x++;
        y++;
      }
      v[k + max] = x;
      if (x >= n && y >= m) {
        break outer;
      }
    }
  }

  // Backtrack
  const hunks: Array<{ type: 'add' | 'del' | 'same'; value: string }> = [];
  let x = n;
  let y = m;

  for (let d = trace.length - 1; d >= 0; d--) {
    const vd = trace[d];
    const k = x - y;
    let prevK: number;
    if (k === -d || (k !== d && vd[k - 1 + max] < vd[k + 1 + max])) {
      prevK = k + 1;
    } else {
      prevK = k - 1;
    }
    const prevX = vd[prevK + max];
    const prevY = prevX - prevK;

    while (x > prevX && y > prevY) {
      hunks.push({ type: 'same', value: a[x - 1] });
      x--;
      y--;
    }

    if (d > 0) {
      if (x === prevX) {
        hunks.push({ type: 'add', value: b[y - 1] });
        y--;
      } else {
        hunks.push({ type: 'del', value: a[x - 1] });
        x--;
      }
    }
  }

  return hunks.reverse();
}

// ── Count tokens ─────────────────────────────────────────────────────────────

function countTokens(text: string): number {
  // Simple approximation: split on whitespace (GPT-4 tokens ~≈ words)
  return text.trim().split(/\s+/).filter(Boolean).length;
}

// ── Main diff function ────────────────────────────────────────────────────────

function computeWordDiff(input: DiffInput): DiffOutput {
  const start = performance.now();

  const { original = '', optimized = '', options } = input;
  const granularity = options?.granularity ?? 'word';

  const aTokens = tokenize(original, granularity);
  const bTokens = tokenize(optimized, granularity);

  const rawHunks = myersDiff(aTokens, bTokens);

  // Merge consecutive hunks of same type for efficiency
  const hunks: DiffHunk[] = [];
  for (const h of rawHunks) {
    const last = hunks[hunks.length - 1];
    if (last && last.type === h.type) {
      last.value += h.value;
      last.count++;
    } else {
      hunks.push({ type: h.type, value: h.value, count: 1 });
    }
  }

  const tokensRemoved = rawHunks.filter((h) => h.type === 'del').length;
  const tokensAdded   = rawHunks.filter((h) => h.type === 'add').length;
  const charsBefore   = original.length;
  const charsAfter    = optimized.length;
  const reductionPct  = charsBefore > 0
    ? Math.max(0, ((charsBefore - charsAfter) / charsBefore) * 100)
    : 0;

  return {
    tokensRemoved,
    tokensAdded,
    charsBefore,
    charsAfter,
    reductionPct,
    hunks,
    computeMs: performance.now() - start,
  };
}

// ── Exposed API ───────────────────────────────────────────────────────────────

const api = {
  diff(input: DiffInput): DiffOutput {
    return computeWordDiff(input);
  },

  ping(): string {
    return 'pong';
  },
};

export type DiffWorkerAPI = typeof api;

expose(api);
