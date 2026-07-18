/**
 * ui/LiveCostGuard.ts
 * ─────────────────────
 * The flagship PromptPilot feature.
 *
 * Watches the active text editor and detects AI prompt patterns.
 * Shows a real-time cost warning before the developer sends a prompt.
 *
 * UX Flow:
 *   Developer types "Refactor authentication"
 *   → PromptPilot detects it in chat/editor
 *   → Shows status bar warning: ⚠ $0.82 detected → Optimize → $0.19
 *   → Button triggers pipelineOrchestrator.run()
 *   → Status bar updates with savings
 */
import * as vscode from 'vscode';
import { pipelineOrchestrator } from '../pipeline/PipelineOrchestrator';
import { repositoryIntelligence } from '../pipeline/RepositoryIntelligence';
import { costIntelligence } from '../pipeline/CostIntelligence';
import { useStore } from '../store';
import { logStructured } from '../utils/logger';
import type { PricingModelKey } from '../store';
import { aiToolSender } from '../services/AiToolSender';
import { taskSuccessMonitor } from '../pipeline/TaskSuccessMonitor';
import type { StatusBarController } from '../core/StatusBarController';

// Minimum chars in a line/selection before we trigger cost guard
const MIN_PROMPT_LENGTH = 10;
const DEBOUNCE_MS = 600;

export class LiveCostGuard implements vscode.Disposable {
  private _disposables: vscode.Disposable[] = [];
  private _debounceTimer: ReturnType<typeof setTimeout> | null = null;
  private _decorationType: vscode.TextEditorDecorationType;
  private _lastPromptText = '';

  // Injected by extension.ts after StatusBarController is created
  private _onCostComputed?: (estimate: { originalCost: number; optimizedCost: number; savings: number; grade: string }) => void;
  /** Injected by CommandRegistry so we can call showEfficiencyScore + showTaskSuccess. */
  statusBar?: StatusBarController;

  constructor(onCostComputed?: LiveCostGuard['_onCostComputed']) {
    this._onCostComputed = onCostComputed;

    // Decoration for inline cost preview (subtle, end-of-line)
    this._decorationType = vscode.window.createTextEditorDecorationType({
      after: {
        color: new vscode.ThemeColor('editorCodeLens.foreground'),
        fontStyle: 'italic',
        margin: '0 0 0 16px',
      },
      rangeBehavior: vscode.DecorationRangeBehavior.ClosedClosed,
    });

    // Watch editor changes
    this._disposables.push(
      vscode.window.onDidChangeTextEditorSelection(
        this._onSelectionChange.bind(this),
      ),
      vscode.workspace.onDidChangeTextDocument(
        this._onDocumentChange.bind(this),
      ),
    );
  }

  // ── Public API ────────────────────────────────────────────────────────────

  /** Call this when a user explicitly triggers optimization via command */
  async runOptimization(prompt: string): Promise<void> {
    const activeFile = vscode.window.activeTextEditor?.document.uri.fsPath
      ? vscode.workspace.asRelativePath(vscode.window.activeTextEditor.document.uri)
      : undefined;

    const pricingModel = vscode.workspace
      .getConfiguration('universal-ai')
      .get<PricingModelKey>('pricingModel') ?? 'claude-sonnet';

    try {
      vscode.window.withProgress(
        { location: vscode.ProgressLocation.Notification, title: '✦ PromptPilot: Optimizing...', cancellable: false },
        async (progress) => {
          progress.report({ message: 'Running pipeline...' });
          const result = await pipelineOrchestrator.run({ rawPrompt: prompt, activeFile, pricingModel });

          // ── Confidence gate ───────────────────────────────────────────────
          // Pipeline exited early — context is insufficient for a useful optimization.
          // Show the user message and stop. Never render empty savings data.
          if (result.lowConfidence) {
            void vscode.window.showWarningMessage(
              `✦ PromptPilot: ${result.lowConfidence.message}`,
              'Open More Files'
            );
            return;
          }

          const { savings, compiled } = result.developerResult;
          const costEstimate = result._internal.costEstimate;

          // Update store with backend-compatible ROI
          const store = useStore.getState();
          store.recordBackendROI({
            cost_saved_usd:    costEstimate.savings.costUsd,
            tokens_saved:      costEstimate.savings.tokensAbsolute,
            compression_pct:   costEstimate.savings.tokenPercent,
            quality_delta:     costEstimate.qualityConfidence / 100,
            retries_avoided:   0,
            actual_cost_usd:   costEstimate.optimized.costUsd,
          }, false);

          // Notify status bar
          this._onCostComputed?.({
            originalCost:  costEstimate.original.costUsd,
            optimizedCost: costEstimate.optimized.costUsd,
            savings:       costEstimate.savings.costPercent,
            grade:         costEstimate.grade,
          });

          // ── Phase 1: Persistent Efficiency Score in status bar ───────────────
          if (result.efficiencyScore && this.statusBar) {
            const monthlySaved = useStore.getState().sessionStats.totalCostSaved;
            this.statusBar.showEfficiencyScore(
              result.efficiencyScore.grade,
              result.efficiencyScore.score,
              monthlySaved,
            );
          }

          // ── Phase 1: Task Success Monitor ──────────────────────────────
          const filesAnalyzed = result._internal.optimizationDiff.includedCount;
          taskSuccessMonitor.startWatching(
            result.traceId,
            savings.moneySavedUsd,
            filesAnalyzed,
            (report) => {
              this.statusBar?.showTaskSuccess({
                successPct:    report.successPct,
                errorsCleared: report.errorsCleared,
                testsPassed:   report.testsPassed,
                buildOk:       report.buildSucceeded,
                costSaved:     report.costSavedUsd,
              });
            },
          );

          // ── Phase 1: One-Click Send buttons in notification ────────────────
          // Show result summary to developer with send actions
          const detectedTool = aiToolSender.detect();
          const sendLabel = detectedTool === 'claude'   ? 'Send to Claude Code'
                          : detectedTool === 'copilot'  ? 'Send to Copilot'
                          : detectedTool === 'vscode-chat' ? 'Send to Chat'
                          : 'Copy to Clipboard';

          const msg = [
            `❖ PromptPilot — Grade ${result.efficiencyScore?.grade ?? costEstimate.grade}`,
            `${savings.percentReduced}% tokens saved`,
            `$${savings.moneySavedUsd.toFixed(4)} saved`,
          ].join(' · ');

          void vscode.window.showInformationMessage(msg, sendLabel, 'Copy').then(async (choice) => {
            if (choice === sendLabel || choice === 'Copy') {
              await aiToolSender.send(
                compiled.userPrompt,
                choice === 'Copy' ? 'clipboard' : detectedTool,
              );
            }
          });
        }
      );
    } catch (err) {
      logStructured('error', 'live-cost-guard', 'optimization failed', { err: String(err) });
      void vscode.window.showErrorMessage(`PromptPilot optimization failed: ${String(err)}`);
    }
  }

  // ── Event handlers ────────────────────────────────────────────────────────

  private _onSelectionChange(event: vscode.TextEditorSelectionChangeEvent): void {
    const editor = event.textEditor;
    const selection = editor.selection;
    if (!selection.isEmpty) {
      const text = editor.document.getText(selection);
      if (text.length >= MIN_PROMPT_LENGTH) {
        this._scheduleGuard(text, editor);
      }
    }
  }

  private _onDocumentChange(event: vscode.TextDocumentChangeEvent): void {
    // Only activate for markdown or plain text (typically chat panels save as untitled/md)
    const lang = event.document.languageId;
    if (lang !== 'markdown' && lang !== 'plaintext' && lang !== 'prompt') { return; }

    const text = event.document.getText();
    if (text.length >= MIN_PROMPT_LENGTH) {
      this._scheduleGuard(text, vscode.window.activeTextEditor);
    }
  }

  private _scheduleGuard(promptText: string, editor?: vscode.TextEditor): void {
    if (this._debounceTimer) { clearTimeout(this._debounceTimer); }
    this._debounceTimer = setTimeout(() => {
      void this._runGuard(promptText, editor);
    }, DEBOUNCE_MS);
  }

  private async _runGuard(promptText: string, editor?: vscode.TextEditor): Promise<void> {
    if (promptText === this._lastPromptText) { return; }
    this._lastPromptText = promptText;

    try {
      const pricingModel = vscode.workspace
        .getConfiguration('universal-ai')
        .get<PricingModelKey>('pricingModel') ?? 'claude-sonnet';

      // Quick cost estimate (no full pipeline run)
      const repoTokens = repositoryIntelligence.getFileCount() > 0
        ? Array.from(repositoryIntelligence.getGraph().nodes.values()).reduce((s, n) => s + n.tokenEstimate, 0)
        : costIntelligence.estimateTokens(promptText) * 40; // rough estimate

      const promptTokens = costIntelligence.estimateTokens(promptText);
      const optimizedTokens = Math.ceil(promptTokens * 0.20); // rough 80% reduction estimate

      const estimate = costIntelligence.estimate(repoTokens, optimizedTokens, 'UNKNOWN', pricingModel);

      // Only show guard if savings are meaningful (>$0.01 or >20% savings)
      if (estimate.original.costUsd < 0.01 || estimate.savings.tokenPercent < 15) { return; }

      this._onCostComputed?.({
        originalCost: estimate.original.costUsd,
        optimizedCost: estimate.optimized.costUsd,
        savings: estimate.savings.costPercent,
        grade: estimate.grade,
      });

      // Show inline decoration if editor available
      if (editor) {
        this._showInlineDecoration(editor, estimate.original.costUsd, estimate.optimized.costUsd, estimate.savings.costPercent);
      }

      // Show notification for expensive prompts
      if (estimate.original.costUsd >= 0.10) {
        this._showCostWarningNotification(estimate.original.costUsd, estimate.optimized.costUsd, promptText);
      }
    } catch (err) {
      // Live guard never crashes the extension
      logStructured('debug', 'live-cost-guard', 'guard check failed silently', { err: String(err) });
    }
  }

  private _showInlineDecoration(
    editor: vscode.TextEditor,
    originalCost: number,
    optimizedCost: number,
    savingsPercent: number,
  ): void {
    const lastLine = editor.document.lineCount - 1;
    const lastChar = editor.document.lineAt(lastLine).text.length;
    const range = new vscode.Range(lastLine, lastChar, lastLine, lastChar);

    editor.setDecorations(this._decorationType, [{
      range,
      renderOptions: {
        after: {
          contentText: `  ⚠ $${originalCost.toFixed(3)} → $${optimizedCost.toFixed(3)} (-${savingsPercent}%) · [Optimize]`,
        },
      },
    }]);

    // Auto-clear decoration after 8s
    setTimeout(() => editor.setDecorations(this._decorationType, []), 8000);
  }

  private _showCostWarningNotification(
    originalCost: number,
    optimizedCost: number,
    promptText: string,
  ): void {
    const fileCount = repositoryIntelligence.getFileCount();
    const msg = fileCount > 0
      ? `⚠️  PromptPilot: Estimated $${originalCost.toFixed(2)} (${fileCount} files) — optimize to ~$${optimizedCost.toFixed(2)}?`
      : `⚠️  PromptPilot: Estimated $${originalCost.toFixed(2)} — optimization available → ~$${optimizedCost.toFixed(2)}`;

    void vscode.window.showWarningMessage(msg, 'Optimize Now', 'Dismiss').then((choice) => {
      if (choice === 'Optimize Now') {
        void this.runOptimization(promptText);
      }
    });
  }

  dispose(): void {
    if (this._debounceTimer) { clearTimeout(this._debounceTimer); }
    this._decorationType.dispose();
    vscode.Disposable.from(...this._disposables).dispose();
  }
}

/** Singleton — created in extension.activate() */
export let liveCostGuard: LiveCostGuard | null = null;

export function createLiveCostGuard(
  onCostComputed?: ConstructorParameters<typeof LiveCostGuard>[0],
): LiveCostGuard {
  liveCostGuard = new LiveCostGuard(onCostComputed);
  return liveCostGuard;
}
