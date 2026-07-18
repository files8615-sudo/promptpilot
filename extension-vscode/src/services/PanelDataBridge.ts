/**
 * services/PanelDataBridge.ts
 * ────────────────────────────
 * Phase 3 — Bridge between pipeline results and the AnalysisPanel webview.
 *
 * After each pipeline run the orchestrator calls push().
 * PanelDataBridge computes all Phase 3 panel data from the real
 * PipelineResult shape and postMessage()s it to the webview.
 *
 * Message types:
 *   p3RoiUpdate    → ROI Dashboard panel
 *   p3ScoreUpdate  → AI Score panel (grade + task success)
 *   p3PredUpdate   → Success Prediction checklist
 *   p3PlanUpdate   → Task Planner (shown only for complex tasks)
 *   p3HealthUpdate → Repository Health Score (Pro)
 *   p3CertUpdate   → Certifications (Pro)
 *   p3LockUpdate   → Context Lock status (Pro)
 */
import * as vscode from 'vscode';
import { useStore }                  from '../store';
import { computeSuccessPrediction }  from '../pipeline/SuccessPredictionEngine';
import { computeTaskPlan }           from '../pipeline/TaskPlannerEngine';
import { computeRepositoryHealth }   from '../pipeline/RepositoryHealthEngine';
import { evaluateCertifications, notifyNewCertifications } from '../services/CertificationEngine';
import { contextLockManager }        from '../services/ContextLockManager';
import { logStructured }             from '../utils/logger';

import type { PipelineResult }       from '../pipeline/PipelineOrchestrator';
import type { PredictionInput }      from '../pipeline/SuccessPredictionEngine';
import type { HealthInput }          from '../pipeline/RepositoryHealthEngine';
import type { CertInput }            from '../services/CertificationEngine';

export class PanelDataBridge {
  private _view: vscode.WebviewView | undefined;
  private _context: vscode.ExtensionContext | undefined;
  private _sessionTaskCount = 0;
  private _policyViolations30d = 0;

  // ── Registration ───────────────────────────────────────────────────────────

  registerView(view: vscode.WebviewView, context: vscode.ExtensionContext): void {
    this._view    = view;
    this._context = context;

    view.onDidChangeVisibility(() => {
      if (view.visible) { void this._pushCached(); }
    });

    logStructured('info', 'panel-bridge', 'registered');
  }

  // ── Main push entry point (called after every pipeline run) ───────────────

  async push(result: PipelineResult): Promise<void> {
    if (!this._view?.visible) { return; }
    this._sessionTaskCount++;

    const store   = useStore.getState();
    const history = store.efficiencyHistory ?? [];
    const recent  = store.recentResults     ?? [];

    // ── ROI Update ─────────────────────────────────────────────────────────
    const totalSaved  = recent.reduce((s, r) => s + (r.costSavedUsd        ?? 0), 0);
    const totalTokens = recent.reduce((s, r) => s + (r.tokensBefore - r.tokensAfter), 0);
    const avgGrade    = result.efficiencyScore.grade;
    const avgScore    = result.efficiencyScore.score;

    this._post('p3RoiUpdate', {
      totalSaved,
      totalTokens,
      requestCount: recent.length,
      avgGrade,
      avgScore,
      recentResults: recent.slice(0, 10).map((r) => ({
        traceId:           r.traceId,
        tokenReductionPct: r.tokenReductionPct,
        costSavedUsd:      r.costSavedUsd,
        grade:             r.grade,
      })),
    });

    // ── Score Update ────────────────────────────────────────────────────────
    const taskHistory = store.taskSuccessHistory ?? [];
    this._post('p3ScoreUpdate', {
      score:       avgScore,
      grade:       avgGrade,
      history:     history.slice(-90),
      taskSuccess: taskHistory.slice(-10),
    });

    // ── Success Prediction ──────────────────────────────────────────────────
    const internal = result._internal;
    if (internal?.intent && internal?.contextPlan) {
      const predInput: PredictionInput = {
        intent:          internal.intent,
        contextPlan:     internal.contextPlan,
        confidence:      { percent: result.lowConfidence?.confidencePercent ?? 90 } as any,
        workspaceLayers: internal.workspaceLayers ?? [],
        diagnosticCount: 0,
        testFailures:    [],
        archStyle:       internal.architectureStyle ?? 'UNKNOWN',
      };
      const pred = computeSuccessPrediction(predInput);
      this._post('p3PredUpdate', pred);

      // ── Task Planner ────────────────────────────────────────────────────
      const plan = computeTaskPlan(
        internal.intent,
      internal.compiledPrompt?.userPrompt ?? '',
        internal.costEstimate?.savings?.costUsd ?? 0.05,
      );
      this._post('p3PlanUpdate', plan);
    }

    // ── Repository Health (Pro) ─────────────────────────────────────────────
    if (internal?.architectureStyle) {
      const tsCount = internal.workspaceLayers.filter(
        (l) => l === 'FRONTEND' || l === 'BACKEND'
      ).length;
      const jsCount = internal.workspaceLayers.filter(
        (l) => l === 'LIBRARY' || l === 'PACKAGES'
      ).length;

      const healthInput: HealthInput = {
        archStyle:         internal.architectureStyle,
        archConfidence:    50,
        archConventions:   [],
        totalFiles:        internal.workspaceLayers.length,
        testFileCount:     internal.workspaceLayers.filter((l) => l === 'TESTS').length,
        documentedSymbols: 0,
        totalSymbols:      Math.max(1, internal.workspaceLayers.length),
        tsFileCount:       tsCount,
        jsFileCount:       jsCount,
        diagnosticErrors:  0,
        policyViolations:  this._policyViolations30d,
        workspaceLayers:   internal.workspaceLayers,
      };
      const health = computeRepositoryHealth(healthInput);
      this._post('p3HealthUpdate', health);
    }

    // ── Certifications (Pro) ────────────────────────────────────────────────
    if (this._context) {
      const prevEarned = this._context.globalState.get<string[]>(
        'promptpilot.earnedCertifications', []
      );
      const certInput: CertInput = {
        efficiencyHistory:   history,
        totalCostSavedUsd:   totalSaved,
        sessionTaskCount:    this._sessionTaskCount,
        policyViolations30d: this._policyViolations30d,
        isPro:               false,   // extend when billing tier is available
      };
      const certs = evaluateCertifications(certInput);
      this._post('p3CertUpdate', certs);
      void notifyNewCertifications(certs, prevEarned, this._context);
    }

    // ── Context Lock status ─────────────────────────────────────────────────
    const lock = contextLockManager.getLock();
    this._post('p3LockUpdate', {
      active:       lock !== null,
      includePaths: lock?.include.length ?? 0,
      excludePaths: lock?.exclude.length ?? 0,
      reason:       lock?.reason ?? '',
    });

    logStructured('debug', 'panel-bridge', 'pushed all', { grade: avgGrade });
  }

  // ── Policy violation tracking ─────────────────────────────────────────────

  recordPolicyViolation(): void {
    this._policyViolations30d++;
  }

  // ── Private ───────────────────────────────────────────────────────────────

  private _post(type: string, data: unknown): void {
    try {
      void this._view?.webview.postMessage({ type, data });
    } catch (err) {
      logStructured('warn', 'panel-bridge', `postMessage failed: ${type}`, { err });
    }
  }

  /** Push cached state when panel becomes visible (no new pipeline run). */
  private _pushCached(): void {
    const store   = useStore.getState();
    const history = store.efficiencyHistory ?? [];
    const recent  = store.recentResults     ?? [];

    if (recent.length === 0) { return; }

    const totalSaved  = recent.reduce((s, r) => s + (r.costSavedUsd ?? 0), 0);
    const totalTokens = recent.reduce((s, r) => s + (r.tokensBefore - r.tokensAfter), 0);
    const last        = recent[recent.length - 1];

    this._post('p3RoiUpdate', {
      totalSaved,
      totalTokens,
      requestCount:  recent.length,
      avgGrade:      last?.grade ?? 'B',
      recentResults: recent.slice(0, 10).map((r) => ({
        traceId:           r.traceId,
        tokenReductionPct: r.tokenReductionPct,
        costSavedUsd:      r.costSavedUsd,
        grade:             r.grade,
      })),
    });

    this._post('p3ScoreUpdate', {
      score:       last?.efficiencyScore ?? 0,
      grade:       last?.grade          ?? 'C',
      history:     history.slice(-90),
      taskSuccess: (store.taskSuccessHistory ?? []).slice(-10),
    });

    const lock = contextLockManager.getLock();
    this._post('p3LockUpdate', {
      active:       lock !== null,
      includePaths: lock?.include.length ?? 0,
      excludePaths: lock?.exclude.length ?? 0,
      reason:       lock?.reason ?? '',
    });
  }
}

/** Singleton — one bridge per VS Code window. */
export const panelDataBridge = new PanelDataBridge();
