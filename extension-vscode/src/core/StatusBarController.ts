/**
 * core/StatusBarController.ts
 * ─────────────────────────────
 * Manages the always-visible ROI status bar item.
 * Subscribes to Zustand store session-stats updates and refreshes
 * the display string whenever totals change.
 *
 * Ownership: created in `activate()`, disposed in `deactivate()`.
 */
import * as vscode from 'vscode';
import { useStore } from '../store';
import type { ConnectivityMode } from '../degraded/DegradedModeManager';

export class StatusBarController implements vscode.Disposable {
  private readonly _item: vscode.StatusBarItem;
  private readonly _unsubscribe: () => void;

  constructor() {
    this._item = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
    this._item.command = 'universal-ai.openPanel';
    this._item.text    = '$(zap) Universal AI';
    this._item.tooltip = 'Click to open Universal AI panel';
    this._item.show();

    // Render immediately with current state, then subscribe
    this._render(useStore.getState().sessionStats);

    this._unsubscribe = useStore.subscribe((state, prev) => {
      if (state.sessionStats !== prev.sessionStats) {
        this._render(state.sessionStats);
      }
    });
  }

  private _render(stats: ReturnType<typeof useStore.getState>['sessionStats']): void {
    if (stats.totalAnalyses > 0) {
      this._item.text    = `$(zap) $${stats.totalCostSaved.toFixed(2)} saved`;
      this._item.tooltip =
        `Universal AI — ${stats.totalAnalyses} analyses | ` +
        `${stats.totalTokensSaved} tokens saved | ` +
        `${stats.totalRetriesAvoided} retries avoided`;
    } else {
      this._item.text    = '$(zap) Universal AI';
      this._item.tooltip = 'Click to open Universal AI panel';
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
    this._unsubscribe();
    this._item.dispose();
  }
}
