/**
 * pipeline/PipelineScheduler.ts
 * ──────────────────────────────
 * Central scheduler for the PromptPilot parallel pipeline.
 *
 * Single responsibility: every engine call flows through here.
 * Engines themselves stay simple — no timeout or retry logic inside them.
 *
 * Responsibilities:
 *  1. Timeout per engine — never block on a slow engine; degrade gracefully
 *  2. Engine health metadata — {engine, status, durationMs, cached}
 *  3. Cancellation — AbortController + request IDs; new run kills previous
 *  4. Incremental execution — per-engine cache keyed by inputs; skip unchanged work
 *  5. Pipeline profiler — per-wave timing for debugging and analytics
 *  6. Predictive prefetch — speculative Wave 1 start on keystroke pause
 */

import { logStructured } from '../utils/logger';

// ─────────────────────────────────────────────────────────────────────────────
//  Engine health & profiling types
// ─────────────────────────────────────────────────────────────────────────────

export interface EngineHealth {
  engine:     string;
  status:     'success' | 'timeout' | 'error' | 'skipped' | 'cached';
  durationMs: number;
  cached:     boolean;
  error?:     string;
}

export interface WaveProfile {
  wave:       number;
  label:      string;
  durationMs: number;
  engines:    EngineHealth[];
}

export interface PipelineProfile {
  traceId:     string;
  totalMs:     number;
  cancelled:   boolean;
  waves:       WaveProfile[];
  /** Engines that timed out this run (quick access for alerting) */
  timedOut:    string[];
  /** Engines whose result was served from incremental cache */
  fromCache:   string[];
}

// ─────────────────────────────────────────────────────────────────────────────
//  Timeout budgets per engine (milliseconds)
//  Tuned conservatively — engines should finish well under these limits.
//  Increase only if a specific engine consistently needs more time.
// ─────────────────────────────────────────────────────────────────────────────

export const ENGINE_TIMEOUTS: Record<string, number> = {
  // Wave 1 — lightweight signal capture
  'WorkspaceIntelligence':    500,
  'ArchitectureIntelligence': 300,
  'GitIntelligence':          100,
  'TerminalIntelligence':     150,
  'ContextAutoCapture':       100,
  'KnowledgeEngine':          200,

  // Wave 2
  'DependencyIntelligence':   200,

  // Wave 3
  'RepositoryIntelligence':  1_000,
  'ContextEngine':             500,

  // Wave 4 — all synchronous in practice but bounded anyway
  'PromptCompiler':            300,
  'CostIntelligence':          100,
  'TokenSimulator':            100,
  'ModelRouter':               100,
  'AIScoreEngine':             100,
  'AiBenchmark':               100,
  'QualityBenchmark':          100,
  'ConfidenceEngine':          100,

  // Wave 5 — trust scans may do regex work
  'SecurityScanner':           300,
  'PolicyEngine':              200,
};

const DEFAULT_TIMEOUT_MS = 500;
const INCREMENTAL_TTL_MS = 30_000; // 30 s

// ─────────────────────────────────────────────────────────────────────────────
//  Incremental cache entry
// ─────────────────────────────────────────────────────────────────────────────

interface CacheEntry<T> {
  result: T;
  at:     number;
}

// ─────────────────────────────────────────────────────────────────────────────
//  Run engine options
// ─────────────────────────────────────────────────────────────────────────────

export interface RunEngineOpts<T> {
  /** Display name — used in health reports and logs */
  engine:      string;
  /** The actual async work */
  fn:          (signal: AbortSignal) => Promise<T>;
  /** Fallback value returned on timeout or error */
  fallback:    T;
  /** AbortSignal from the current pipeline run */
  signal:      AbortSignal;
  /**
   * Optional cache key. If provided and a fresh entry exists,
   * the engine is skipped and the cached value returned immediately.
   * Pass a string that captures all inputs the engine depends on.
   */
  cacheKey?:   string;
  /** Override the default timeout for this engine */
  timeoutMs?:  number;
}

// ─────────────────────────────────────────────────────────────────────────────
//  Wave task map — { engineName: () => Promise<T> }
// ─────────────────────────────────────────────────────────────────────────────

export type WaveTask<T> = {
  engine:    string;
  fn:        (signal: AbortSignal) => Promise<T>;
  fallback:  T;
  cacheKey?: string;
};

// ─────────────────────────────────────────────────────────────────────────────
//  PipelineScheduler
// ─────────────────────────────────────────────────────────────────────────────

export class PipelineScheduler {
  /** Incremental cache: cacheKey → {result, at} */
  private readonly _cache = new Map<string, CacheEntry<unknown>>();

  /** Current run's AbortController — replaced on every new run */
  private _controller: AbortController | null = null;

  /** Accumulated wave profiles for the current run */
  private _waves: WaveProfile[] = [];

  // ── Cancellation ────────────────────────────────────────────────────────────

  /**
   * Call at the start of every `PipelineOrchestrator.run()`.
   * Cancels the previous run and returns a fresh AbortSignal.
   */
  beginRun(): AbortSignal {
    if (this._controller) {
      this._controller.abort('superseded');
      logStructured('info', 'scheduler', 'previous run cancelled — superseded by new request');
    }
    this._controller = new AbortController();
    this._waves = [];
    return this._controller.signal;
  }

  /** Manually cancel the current run (e.g. user closes the editor tab) */
  cancel(reason = 'user-cancelled'): void {
    this._controller?.abort(reason);
  }

  // ── Single engine runner ─────────────────────────────────────────────────

  /**
   * Run one engine with:
   *  - timeout (ENGINE_TIMEOUTS or opts.timeoutMs)
   *  - AbortSignal propagation
   *  - Incremental cache check
   *  - EngineHealth metadata
   */
  async runEngine<T>(opts: RunEngineOpts<T>): Promise<{ value: T; health: EngineHealth }> {
    const { engine, fn, fallback, signal, cacheKey } = opts;
    const timeoutMs = opts.timeoutMs ?? ENGINE_TIMEOUTS[engine] ?? DEFAULT_TIMEOUT_MS;
    const t0 = Date.now();

    // ── Cancelled before we even start ──────────────────────────────────────
    if (signal.aborted) {
      return {
        value:  fallback,
        health: { engine, status: 'skipped', durationMs: 0, cached: false },
      };
    }

    // ── Incremental cache check ──────────────────────────────────────────────
    if (cacheKey) {
      const entry = this._cache.get(cacheKey) as CacheEntry<T> | undefined;
      if (entry && Date.now() - entry.at < INCREMENTAL_TTL_MS) {
        return {
          value:  entry.result,
          health: { engine, status: 'cached', durationMs: 0, cached: true },
        };
      }
    }

    // ── Race: engine vs timeout vs cancellation ──────────────────────────────
    let status: EngineHealth['status'] = 'success';
    let errorMsg: string | undefined;

    const enginePromise = fn(signal).catch((err: unknown): T => {
      const msg = err instanceof Error ? err.message : String(err);
      if (signal.aborted) {
        status   = 'skipped';
        errorMsg = 'cancelled';
      } else {
        status   = 'error';
        errorMsg = msg;
        logStructured('warn', 'scheduler', `engine error: ${engine}`, { error: msg });
      }
      return fallback;
    });

    const timeoutPromise = new Promise<T>(resolve =>
      setTimeout(() => {
        status   = 'timeout';
        errorMsg = `exceeded ${timeoutMs}ms`;
        logStructured('warn', 'scheduler', `engine timeout: ${engine}`, { timeoutMs });
        resolve(fallback);
      }, timeoutMs)
    );

    const value = await Promise.race([enginePromise, timeoutPromise]);


    const durationMs = Date.now() - t0;

    // ── Store in incremental cache on success ────────────────────────────────
    if (cacheKey && status === 'success') {
      this._cache.set(cacheKey, { result: value, at: Date.now() });
    }

    return {
      value,
      health: { engine, status, durationMs, cached: false, error: errorMsg },
    };
  }

  // ── Wave runner ─────────────────────────────────────────────────────────────

  /**
   * Run a set of named engine tasks in parallel, collecting health metadata.
   * Returns typed results plus a WaveProfile for the pipeline profiler.
   */
  async runWave<Results extends Record<string, unknown>>(
    waveNumber: number,
    label: string,
    tasks: { [K in keyof Results]: WaveTask<Results[K]> },
    signal: AbortSignal,
  ): Promise<{ results: Results; profile: WaveProfile }> {
    const waveStart = Date.now();
    const keys = Object.keys(tasks) as (keyof Results)[];

    const settled = await Promise.all(
      keys.map(k => {
        const task = tasks[k];
        return this.runEngine({
          engine:   task.engine,
          fn:       task.fn,
          fallback: task.fallback,
          signal,
          cacheKey: task.cacheKey,
        }).then(r => ({ key: k, value: r.value, health: r.health }));
      })
    );

    const results = {} as Results;
    const engines: EngineHealth[] = [];
    for (const s of settled) {
      results[s.key] = s.value as Results[typeof s.key];
      engines.push(s.health);
    }

    const profile: WaveProfile = {
      wave:      waveNumber,
      label,
      durationMs: Date.now() - waveStart,
      engines,
    };

    this._waves.push(profile);
    return { results, profile };
  }

  // ── Profile builder ──────────────────────────────────────────────────────────

  buildProfile(traceId: string, totalMs: number, cancelled: boolean): PipelineProfile {
    const timedOut  = this._waves.flatMap(w => w.engines.filter(e => e.status === 'timeout').map(e => e.engine));
    const fromCache = this._waves.flatMap(w => w.engines.filter(e => e.status === 'cached').map(e => e.engine));
    return { traceId, totalMs, cancelled, waves: [...this._waves], timedOut, fromCache };
  }

  // ── Predictive prefetch ──────────────────────────────────────────────────────

  /**
   * Speculative Wave 1 — call this after ~500ms of user inactivity.
   * Results are stored in the incremental cache.
   * When the user clicks "Optimize", Wave 1 returns instantly from cache.
   */
  async prefetchWave1(cacheKeys: {
    workspace:    string;
    architecture: string;
    git:          string;
    knowledge:    string;
  }, imports: {
    workspaceIntelligence:    { analyze: () => Promise<unknown> };
    architectureIntelligence: { analyze: () => Promise<unknown> };
    gitIntelligence:          { getGitInfo: () => Promise<unknown> };
    knowledgeEngine:          { getGuidelines: () => Promise<unknown> };
  }): Promise<void> {
    // Use a separate non-cancellable signal so prefetch survives between runs
    const signal = new AbortController().signal;

    logStructured('info', 'scheduler', 'prefetch wave 1 started');

    await Promise.all([
      this.runEngine({ engine: 'WorkspaceIntelligence',    fn: () => imports.workspaceIntelligence.analyze(),    fallback: null, signal, cacheKey: cacheKeys.workspace }),
      this.runEngine({ engine: 'ArchitectureIntelligence', fn: () => imports.architectureIntelligence.analyze(), fallback: null, signal, cacheKey: cacheKeys.architecture }),
      this.runEngine({ engine: 'GitIntelligence',          fn: () => imports.gitIntelligence.getGitInfo(),       fallback: null, signal, cacheKey: cacheKeys.git }),
      this.runEngine({ engine: 'KnowledgeEngine',          fn: () => imports.knowledgeEngine.getGuidelines(),    fallback: '',   signal, cacheKey: cacheKeys.knowledge }),
    ]);

    logStructured('info', 'scheduler', 'prefetch wave 1 complete — results cached');
  }

  /** Evict a specific cache entry (e.g. after a file save event) */
  invalidate(cacheKey: string): void {
    this._cache.delete(cacheKey);
  }

  /** Evict all entries (e.g. on workspace reload) */
  invalidateAll(): void {
    this._cache.clear();
  }
}

/** Singleton — shared across all pipeline runs */
export const pipelineScheduler = new PipelineScheduler();
