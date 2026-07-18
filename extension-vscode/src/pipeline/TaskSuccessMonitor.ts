/**
 * pipeline/TaskSuccessMonitor.ts
 * ───────────────────────────────
 * Task Success Intelligence™ — The North Star Feature.
 *
 * After an AI send, watches VS Code signals for up to 120 seconds:
 *   • DiagnosticsEngine: did compiler errors clear?
 *   • TerminalIntelligence: did tests pass?
 *   • vscode.tasks.onDidEndTaskProcess: did build succeed?
 *
 * Emits a TaskSuccessReport once evidence is collected.
 * The report is persisted to the store and shown in the status bar.
 *
 * This converts "prompt quality" into "task outcome" — the metric
 * developers actually care about.
 *
 * Correlation: linked to a traceId so the report belongs to the
 * correct optimization run, never a prior one.
 */
import * as vscode from 'vscode';
import { diagnosticsEngine }  from './DiagnosticsEngine';
import { logStructured }      from '../utils/logger';
import { useStore, type TaskSuccessHistoryEntry } from '../store';

export interface TaskSuccessReport {
  traceId:        string;
  successPct:     number;     // 0–100 weighted score
  errorsCleared:  boolean;
  testsPassed:    boolean | null;   // null = no tests in terminal
  buildSucceeded: boolean | null;   // null = no build task detected
  oneRequest:     boolean;          // no retry within 60s
  costSavedUsd:   number;
  filesAnalyzed:  number;
  durationMs:     number;
}

// Weights aligned to EfficiencyScoreEngine.taskSuccess dimension
const W_ERRORS   = 0.40;
const W_TESTS    = 0.35;
const W_BUILD    = 0.25;

// How long to watch after the AI send (ms)
const WATCH_WINDOW_MS   = 120_000;
// Poll interval for diagnostics (ms)
const POLL_INTERVAL_MS  =   5_000;

export class TaskSuccessMonitor {
  private _active: Map<string, {
    timer:         ReturnType<typeof setInterval>;
    deadline:      ReturnType<typeof setTimeout>;
    errsBefore:    number;
    startTs:       number;
    taskListener:  vscode.Disposable;
    costSavedUsd:  number;
    filesAnalyzed: number;
    buildOk:       boolean | null;
    testsPassed:   boolean | null;
    resolved:      boolean;
  }> = new Map();

  /**
   * Start watching for task success after an optimized prompt is sent.
   * Resolves when evidence is collected or the watch window expires.
   *
   * @param traceId       Pipeline trace ID for correlation
   * @param costSavedUsd  From PipelineResult.developerResult.savings.moneySavedUsd
   * @param filesAnalyzed From PipelineResult._internal.optimizationDiff.includedCount
   * @param onReport      Callback when report is ready
   */
  startWatching(
    traceId:       string,
    costSavedUsd:  number,
    filesAnalyzed: number,
    onReport:      (report: TaskSuccessReport) => void,
  ): void {
    // Snapshot diagnostics BEFORE the AI responds so we can measure delta
    const errsBefore = diagnosticsEngine.getDiagnostics().length;
    const startTs    = Date.now();

    let buildOk:     boolean | null = null;
    let testsPassed: boolean | null = null;

    // Watch VS Code task process exits (build tasks — tsc, npm run build, etc.)
    const taskListener = vscode.tasks.onDidEndTaskProcess((e) => {
      const name = e.execution.task.name.toLowerCase();
      // Only care about build tasks, not test tasks (test results come from terminal)
      if (/build|compile|tsc|webpack|vite|esbuild/.test(name)) {
        buildOk = e.exitCode === 0;
        logStructured('info', 'task-success', `build task "${name}" exited ${e.exitCode}`, { traceId });
      }
      if (/test|jest|vitest|pytest|mocha|karma/.test(name)) {
        testsPassed = e.exitCode === 0;
        logStructured('info', 'task-success', `test task "${name}" exited ${e.exitCode}`, { traceId });
      }
    });

    const resolve = (reason: string) => {
      const ctx = this._active.get(traceId);
      if (!ctx || ctx.resolved) { return; }
      ctx.resolved = true;

      clearInterval(ctx.timer);
      clearTimeout(ctx.deadline);
      ctx.taskListener.dispose();
      this._active.delete(traceId);

      const errsAfter     = diagnosticsEngine.getDiagnostics().length;
      const errorsCleared = errsAfter < errsBefore || (errsBefore === 0 && errsAfter === 0);
      const oneRequest    = (Date.now() - startTs) < 60_000;

      // ── Weighted success score ────────────────────────────────────────────
      let score = 0;
      let total = 0;

      // Errors: always measured (diagnostics always available)
      score += errorsCleared ? W_ERRORS * 100 : 0;
      total += W_ERRORS;

      // Tests: only included if evidence found
      if (ctx.testsPassed !== null) {
        score += ctx.testsPassed ? W_TESTS * 100 : 0;
        total += W_TESTS;
      }

      // Build: only included if evidence found
      if (ctx.buildOk !== null) {
        score += ctx.buildOk ? W_BUILD * 100 : 0;
        total += W_BUILD;
      }

      const successPct = total > 0
        ? Math.round(score / total)
        : errorsCleared ? 80 : 40;   // fallback when only errors measurable

      const report: TaskSuccessReport = {
        traceId,
        successPct,
        errorsCleared,
        testsPassed:    ctx.testsPassed,
        buildSucceeded: ctx.buildOk,
        oneRequest,
        costSavedUsd,
        filesAnalyzed,
        durationMs: Date.now() - startTs,
      };

      logStructured('info', 'task-success', `report ready (${reason})`, { traceId, successPct });

      // Persist to store
      const entry: TaskSuccessHistoryEntry = {
        traceId,
        ts:             Date.now(),
        successPct,
        errorsCleared,
        testsPassed:    ctx.testsPassed,
        buildSucceeded: ctx.buildOk,
        oneRequest,
        costSavedUsd,
        filesAnalyzed,
      };
      useStore.getState().addTaskSuccess(entry);

      onReport(report);
    };

    const timer = setInterval(() => {
      const ctx = this._active.get(traceId);
      if (!ctx) { return; }

      // Keep build/test state in sync from the closure
      if (buildOk    !== null) { ctx.buildOk    = buildOk; }
      if (testsPassed !== null) { ctx.testsPassed = testsPassed; }

      const errsNow = diagnosticsEngine.getDiagnostics().length;
      // Resolve early if errors cleared AND at least one build/test signal received
      if (errsNow < errsBefore && (buildOk !== null || testsPassed !== null)) {
        resolve('early-all-signals');
      }
    }, POLL_INTERVAL_MS);

    const deadline = setTimeout(() => resolve('deadline'), WATCH_WINDOW_MS);

    this._active.set(traceId, {
      timer, deadline, errsBefore, startTs,
      taskListener, costSavedUsd, filesAnalyzed,
      buildOk: null, testsPassed: null, resolved: false,
    });

    logStructured('info', 'task-success', 'watching started', { traceId, errsBefore, watchMs: WATCH_WINDOW_MS });
  }

  /** Cancel all active watches (e.g. on extension deactivate). */
  disposeAll(): void {
    for (const [, ctx] of this._active) {
      clearInterval(ctx.timer);
      clearTimeout(ctx.deadline);
      ctx.taskListener.dispose();
    }
    this._active.clear();
  }
}

/** Singleton */
export const taskSuccessMonitor = new TaskSuccessMonitor();
