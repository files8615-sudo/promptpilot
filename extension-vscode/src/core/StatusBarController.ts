/**
 * core/StatusBarController.ts
 * ─────────────────────────────
 * Manages the always-visible ROI status bar item.
 * Subscribes to Zustand store session-stats updates and refreshes
 * the display string whenever totals change.
 *
 * Ownership: created in `activate()`, disposed in `deactivate()`.
 *
 * PromptPilot additions:
 *   - showCostGuard(): displays live cost warning (⚠ before → after)
 *   - showPipelineResult(): displays grade + savings after optimization
 */
import * as vscode from 'vscode';
import { useStore } from '../store';
import type { ConnectivityMode } from '../degraded/DegradedModeManager';
import type { EfficiencyGrade } from '../pipeline/EfficiencyScoreEngine';

export class StatusBarController implements vscode.Disposable {
  private readonly _item: vscode.StatusBarItem;
  private readonly _unsubscribe: () => void;
  private _resetTimer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    this._item = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
    this._item.command = 'universal-ai.openPanel';
    this._item.text    = '$(zap) PromptPilot';
    this._item.tooltip = 'PromptPilot — Click to open panel';
    this._item.show();

    // Render immediately with current state, then subscribe
    this._render(useStore.getState().sessionStats);

    this._unsubscribe = useStore.subscribe((state, prev) => {
      if (state.sessionStats !== prev.sessionStats) {
        this._render(state.sessionStats);
      }
    });
  }

  /**
   * Shows a cost warning in the status bar when Live Cost Guard detects
   * an expensive prompt. Reverts to ROI display after 15 seconds.
   */
  showCostGuard(opts: { originalCost: number; optimizedCost: number; savings: number; grade: string }): void {
    if (this._resetTimer) { clearTimeout(this._resetTimer); }
    const savingsFmt = opts.savings > 0 ? `-${opts.savings}%` : '—';
    this._item.text = `$(warning) $${opts.originalCost.toFixed(2)} → $${opts.optimizedCost.toFixed(2)} (${savingsFmt}) · Optimize`;
    this._item.tooltip = [
      `⚠️ PromptPilot detected an expensive prompt`,
      `Before: $${opts.originalCost.toFixed(4)}`,
      `After optimization: $${opts.optimizedCost.toFixed(4)}`,
      `Savings: ${opts.savings}%   Grade: ${opts.grade}`,
      `Click to run [ Optimize with PromptPilot ]`,
    ].join('\n');
    this._item.backgroundColor = new vscode.ThemeColor('statusBarItem.warningBackground');
    this._item.command = 'universal-ai.optimizeCurrentPrompt';

    this._resetTimer = setTimeout(() => this._restoreDefault(), 15_000);
  }

  /**
   * Shows the pipeline result (grade + savings) after optimization completes.
   * Reverts after 20 seconds.
   */
  showPipelineResult(opts: { grade: string; tokenPercent: number; costUsd: number; model: string }): void {
    if (this._resetTimer) { clearTimeout(this._resetTimer); }
    this._item.text = `$(check) Grade ${opts.grade} · ${opts.tokenPercent}% saved · $${opts.costUsd.toFixed(4)}`;
    this._item.tooltip = [
      `✓ PromptPilot optimization complete`,
      `Grade: ${opts.grade}`,
      `Token reduction: ${opts.tokenPercent}%`,
      `Estimated cost: $${opts.costUsd.toFixed(4)}`,
      `Model: ${opts.model}`,
    ].join('\n');
    this._item.backgroundColor = undefined;
    this._item.command = 'universal-ai.showContextHeatmap';

    this._resetTimer = setTimeout(() => this._restoreDefault(), 20_000);
  }

  /**
   * Shows the persistent AI Efficiency Score™ grade in the status bar.
   * Called after every pipeline run. Does NOT auto-revert — grade persists
   * until the next optimization or connectivity mode change.
   */
  showEfficiencyScore(grade: EfficiencyGrade, score: number, monthlySaved: number): void {
    if (this._resetTimer) { clearTimeout(this._resetTimer); this._resetTimer = null; }
    this._item.text    = `$(zap) PromptPilot · Grade ${grade} · $${monthlySaved.toFixed(2)} saved`;
    this._item.tooltip = [
      `PromptPilot AI Efficiency Score™`,
      `Grade: ${grade}  (${score}/100)`,
      `Monthly savings: $${monthlySaved.toFixed(2)}`,
      `Click to open dashboard`,
    ].join('\n');
    this._item.backgroundColor = undefined;
    this._item.command = 'universal-ai.openPanel';
  }

  /**
   * Shows a Task Success notification after AI responds.
   * Green background on success, warning on partial, error on failure.
   * Reverts to grade display after 25 seconds.
   */
  showTaskSuccess(opts: {
    successPct:    number;
    errorsCleared: boolean;
    testsPassed:   boolean | null;
    buildOk:       boolean | null;
    costSaved:     number;
  }): void {
    if (this._resetTimer) { clearTimeout(this._resetTimer); }

    const icon  = opts.successPct >= 80 ? '$(pass-filled)' : opts.successPct >= 50 ? '$(warning)' : '$(error)';
    const label = opts.successPct >= 80 ? 'Task Complete' : opts.successPct >= 50 ? 'Partial Success' : 'Needs Retry';

    const lines: string[] = [
      `PromptPilot — Task Success Report`,
      `Overall: ${opts.successPct}%  (${label})`,
      opts.errorsCleared      ? `✓ Compiler errors cleared`         : `✗ Compiler errors remain`,
      opts.testsPassed === true  ? `✓ Tests passed`
        : opts.testsPassed === false ? `✗ Tests failed`
        : `— No tests detected`,
      opts.buildOk === true      ? `✓ Build succeeded`
        : opts.buildOk === false   ? `✗ Build failed`
        : `— No build detected`,
      `Saved: $${opts.costSaved.toFixed(4)}`,
      `Click to view full report`,
    ];

    this._item.text    = `${icon} ${label} · ${opts.successPct}% · $${opts.costSaved.toFixed(4)} saved`;
    this._item.tooltip = lines.join('\n');
    this._item.backgroundColor = opts.successPct >= 80
      ? new vscode.ThemeColor('statusBarItem.prominentBackground')
      : opts.successPct >= 50
        ? new vscode.ThemeColor('statusBarItem.warningBackground')
        : new vscode.ThemeColor('statusBarItem.errorBackground');
    this._item.command = 'universal-ai.openPanel';

    this._resetTimer = setTimeout(() => this._restoreDefault(), 25_000);
  }

  private _restoreDefault(): void {
    this._item.backgroundColor = undefined;
    this._item.command = 'universal-ai.openPanel';
    this._render(useStore.getState().sessionStats);
  }

  private _render(stats: ReturnType<typeof useStore.getState>['sessionStats']): void {
    const { efficiencyHistory } = useStore.getState();
    const latestGrade = efficiencyHistory[0]?.grade;

    if (stats.totalAnalyses > 0) {
      const gradeStr = latestGrade ? ` · Grade ${latestGrade}` : '';
      this._item.text    = `$(zap) PromptPilot${gradeStr} · $${stats.totalCostSaved.toFixed(2)} saved`;
      this._item.tooltip =
        `PromptPilot — ${stats.totalAnalyses} analyses | ` +
        `${stats.totalTokensSaved} tokens saved | ` +
        `${stats.totalRetriesAvoided} retries avoided`;
    } else {
      this._item.text    = '$(zap) PromptPilot';
      this._item.tooltip = 'PromptPilot — Click to open panel';
    }
  }

  setConnectivityMode(mode: ConnectivityMode): void {
    switch (mode) {
      case 'ONLINE':
        this._item.text = '$(zap) Universal AI';
        this._item.tooltip = 'PromptPilot: Connected';
        this._item.backgroundColor = undefined;
        break;
      case 'DEGRADED':
        this._item.text = '$(warning) AI Runtime';
        this._item.tooltip = 'PromptPilot: Degraded — some services unavailable';
        this._item.backgroundColor = new vscode.ThemeColor('statusBarItem.warningBackground');
        break;
      case 'OFFLINE':
        this._item.text = '$(error) AI Runtime ✗ Offline';
        this._item.tooltip = 'PromptPilot: Offline — showing cached results only';
        this._item.backgroundColor = new vscode.ThemeColor('statusBarItem.errorBackground');
        break;
      case 'RECOVERING':
        this._item.text = '$(sync~spin) AI Runtime';
        this._item.tooltip = 'PromptPilot: Reconnecting...';
        this._item.backgroundColor = undefined;
        break;
    }
  }

  dispose(): void {
    if (this._resetTimer) { clearTimeout(this._resetTimer); }
    this._unsubscribe();
    this._item.dispose();
  }
}
