/**
 * services/AutoModeController.ts
 * ────────────────────────────────
 * Initiative 2 — AI Auto Mode
 *
 * Transparent background optimization. Developer types → PromptPilot
 * optimizes silently → AI receives the optimized prompt. Zero friction.
 *
 * Safeguards (all must pass to auto-send):
 *   1. Confidence gate:    pipelineResult.efficiencyScore.score ≥ 60
 *   2. Cost gate:          savings.percentReduced ≥ 20%
 *   3. Security gate:      trust.securityPassed && trust.policyPassed
 *
 * Status bar always shows: "⚡ Auto · $0.08 · Sent to Claude"
 * Developer can pause:  Ctrl+Shift+P → PromptPilot: Pause Auto Mode
 *
 * Integration mechanisms (in priority order):
 *   1. VS Code Chat API  — @promptpilot participant intercepts
 *   2. Clipboard monitor — developer copies prompt → replaced
 *   3. Manual panel      — developer types in PromptPilot panel
 */
import * as vscode from 'vscode';
import { logStructured }       from '../utils/logger';
import { aiToolSender }        from './AiToolSender';

const CONFIG_KEY     = 'universal-ai.enableAutoMode';
const POLL_MS        = 250;    // clipboard poll interval
const MIN_SCORE      = 60;     // minimum efficiency score to auto-send
const MIN_SAVINGS    = 20;     // minimum % token reduction to auto-send

export type AutoModeStatus = 'active' | 'paused' | 'disabled';

export class AutoModeController implements vscode.Disposable {
  private _timer:   ReturnType<typeof setInterval> | null = null;
  private _status:  AutoModeStatus = 'disabled';
  private _lastClipboard = '';
  private _statusBar: vscode.StatusBarItem;
  private _subs: vscode.Disposable[] = [];

  constructor() {
    this._statusBar = vscode.window.createStatusBarItem(
      vscode.StatusBarAlignment.Right,
      98,   // just left of the main PromptPilot grade item
    );
    this._statusBar.command = 'universal-ai.toggleAutoMode';
  }

  // ── Lifecycle ──────────────────────────────────────────────────────────────

  activate(context: vscode.ExtensionContext): void {
    this._subs.push(
      vscode.commands.registerCommand('universal-ai.toggleAutoMode', () => this._toggle()),
      vscode.commands.registerCommand('universal-ai.pauseAutoMode',  () => this._pause()),
    );

    // Honour workspace setting
    this._applyConfig();
    this._subs.push(
      vscode.workspace.onDidChangeConfiguration((e) => {
        if (e.affectsConfiguration(CONFIG_KEY)) { this._applyConfig(); }
      }),
    );

    context.subscriptions.push(this, ...this._subs);
    logStructured('info', 'auto-mode', `activated — status=${this._status}`);
  }

  dispose(): void {
    this._stopPoll();
    this._statusBar.dispose();
    this._subs.forEach((d) => d.dispose());
  }

  // ── Status accessors ──────────────────────────────────────────────────────

  get status(): AutoModeStatus { return this._status; }
  get isActive(): boolean      { return this._status === 'active'; }

  // ── Auto-send gate ────────────────────────────────────────────────────────
  /**
   * Called by LiveCostGuard after pipeline completes.
   * Checks all three gates; if passed, dispatches to detected AI tool.
   * Returns true if auto-sent, false if gated out.
   */
  async tryAutoSend(
    optimizedPrompt: string,
    efficiencyScore: number,
    savingsPct: number,
    securityPassed: boolean,
  ): Promise<boolean> {
    if (!this.isActive) { return false; }

    // Gate checks
    if (efficiencyScore < MIN_SCORE) {
      logStructured('debug', 'auto-mode', 'gated — low score', { efficiencyScore });
      return false;
    }
    if (savingsPct < MIN_SAVINGS) {
      logStructured('debug', 'auto-mode', 'gated — low savings', { savingsPct });
      return false;
    }
    if (!securityPassed) {
      logStructured('warn', 'auto-mode', 'gated — security/policy check failed');
      return false;
    }

    // All gates passed — dispatch
    const result = await aiToolSender.send(optimizedPrompt);
    const sent = result.success;

    if (sent) {
      const savedPct = Math.round(savingsPct);
      this._statusBar.text    = `⚡ Auto · ${savedPct}% cheaper · Sent`;
      this._statusBar.tooltip = `Auto Mode: optimized and sent automatically (${savedPct}% token savings)`;
      this._statusBar.backgroundColor = new vscode.ThemeColor('statusBarItem.prominentBackground');

      // Reset colour after 4 seconds
      setTimeout(() => {
        this._renderStatusBar();
      }, 4000);

      logStructured('info', 'auto-mode', 'auto-sent', { savingsPct, efficiencyScore });
    }

    return sent;
  }

  // ── Clipboard monitor ─────────────────────────────────────────────────────
  /**
   * Lightweight clipboard poll. When the developer copies text that looks
   * like a prompt (>20 chars, not a file path), it's handed to the pipeline
   * via a debounced prefetch so results are ready by the time they paste.
   */
  private _startPoll(): void {
    if (this._timer) { return; }
    this._timer = setInterval(() => void this._pollClipboard(), POLL_MS);
  }

  private _stopPoll(): void {
    if (this._timer) {
      clearInterval(this._timer);
      this._timer = null;
    }
  }

  private async _pollClipboard(): Promise<void> {
    try {
      const text = await vscode.env.clipboard.readText();
      if (text === this._lastClipboard || text.length < 20) { return; }
      this._lastClipboard = text;

      // Not a file path or URL — looks like prompt text
      if (!text.startsWith('/') && !text.startsWith('http') && !text.includes('\n\n---')) {
        // Fire prefetch hint via a custom VS Code command (if registered)
        void vscode.commands.executeCommand('universal-ai.prefetchPrompt', text).then(
          undefined, () => { /* command may not be registered in all contexts */ }
        );
        logStructured('debug', 'auto-mode', 'clipboard prompt detected', { length: text.length });
      }
    } catch {
      // Clipboard read failure — not critical
    }
  }

  // ── Private helpers ───────────────────────────────────────────────────────

  private _toggle(): void {
    if (this._status === 'active') {
      this._pause();
    } else {
      this._resume();
    }
  }

  private _pause(): void {
    this._status = 'paused';
    this._stopPoll();
    this._renderStatusBar();
    void vscode.window.showInformationMessage(
      '⏸ PromptPilot Auto Mode paused. Click the status bar item to resume.',
    );
    logStructured('info', 'auto-mode', 'paused');
  }

  private _resume(): void {
    this._status = 'active';
    this._startPoll();
    this._renderStatusBar();
    void vscode.window.showInformationMessage(
      '⚡ PromptPilot Auto Mode active. Prompts will be optimized automatically.',
    );
    logStructured('info', 'auto-mode', 'resumed');
  }

  private _applyConfig(): void {
    const enabled = vscode.workspace.getConfiguration().get<boolean>(CONFIG_KEY, false);
    if (enabled) {
      this._status = 'active';
      this._startPoll();
    } else {
      this._status = 'disabled';
      this._stopPoll();
    }
    this._renderStatusBar();
  }

  private _renderStatusBar(): void {
    switch (this._status) {
      case 'active':
        this._statusBar.text            = '⚡ Auto Mode';
        this._statusBar.tooltip         = 'PromptPilot Auto Mode: ON — click to pause';
        this._statusBar.backgroundColor = undefined;
        this._statusBar.show();
        break;
      case 'paused':
        this._statusBar.text            = '⏸ Auto Mode';
        this._statusBar.tooltip         = 'PromptPilot Auto Mode: PAUSED — click to resume';
        this._statusBar.backgroundColor = new vscode.ThemeColor('statusBarItem.warningBackground');
        this._statusBar.show();
        break;
      case 'disabled':
        this._statusBar.hide();
        break;
    }
  }
}

/** Singleton — one controller per VS Code window. */
export const autoModeController = new AutoModeController();
