/**
 * commands/CommandRegistry.ts
 * ─────────────────────────────
 * Registers all VS Code commands for the Universal AI extension.
 *
 * Design:
 *  - One `register()` call per command — each is self-contained.
 *  - All dependencies injected via `CommandDeps` — no module-level singletons.
 *  - Returns a single `vscode.Disposable` that clears every registration on dispose.
 *  - The audit log output channel is created here (command owns its lifecycle).
 */
import * as vscode from 'vscode';
import { AuthService } from '../auth/AuthService';
import { securityGuard } from '../security/SecurityGuard';
import { eventClient } from '../transport/EventClient';
import { logStructured } from '../utils/logger';
import type { AnalysisPanelProvider } from '../panels/AnalysisPanel';
import { pipelineOrchestrator } from '../pipeline/PipelineOrchestrator';
import { repositoryIntelligence } from '../pipeline/RepositoryIntelligence';
import { contextHeatmapView } from '../ui/ContextHeatmapView';
import { createLiveCostGuard } from '../ui/LiveCostGuard';
import type { StatusBarController } from '../core/StatusBarController';
import { aiToolSender } from '../services/AiToolSender';
import { useStore } from '../store';

export interface CommandDeps {
  context: vscode.ExtensionContext;
  auth: AuthService;
  /** Nullable — provider registered separately after commands */
  analysisProvider: () => AnalysisPanelProvider | null;
  statusBar?: StatusBarController;
}

export function registerCommands(deps: CommandDeps): vscode.Disposable {
  const { auth, analysisProvider, statusBar } = deps;
  const disposables: vscode.Disposable[] = [];

  function cmd(id: string, handler: (...args: unknown[]) => unknown): void {
    disposables.push(vscode.commands.registerCommand(id, handler));
  }

  // ── PromptPilot: Optimize current prompt ───────────────────────────────────
  // This is the primary user-facing action triggered by Live Cost Guard.
  let _lastKnownPrompt = '';

  const liveCostGuard = createLiveCostGuard((estimate) => {
    statusBar?.showCostGuard(estimate);
  });
  // Inject statusBar so Phase 1 features (efficiency score, task success) can update it
  if (statusBar) { liveCostGuard.statusBar = statusBar; }
  disposables.push(liveCostGuard);

  cmd('universal-ai.optimizeCurrentPrompt', async () => {
    const editor = vscode.window.activeTextEditor;
    const promptText = editor
      ? (editor.selection.isEmpty ? editor.document.getText() : editor.document.getText(editor.selection))
      : _lastKnownPrompt;

    if (!promptText || promptText.length < 5) {
      void vscode.window.showWarningMessage('PromptPilot: No prompt text found. Select text or open a prompt file.');
      return;
    }
    _lastKnownPrompt = promptText;
    await liveCostGuard.runOptimization(promptText);
  });

  // ── PromptPilot: Show Context Heatmap ─────────────────────────────────────
  cmd('universal-ai.showContextHeatmap', async () => {
    const editor = vscode.window.activeTextEditor;
    const promptText = editor
      ? (editor.selection.isEmpty ? editor.document.getText() : editor.document.getText(editor.selection))
      : 'Show me what context PromptPilot would select';

    const activeFile = editor
      ? vscode.workspace.asRelativePath(editor.document.uri)
      : undefined;

    try {
      const result = await pipelineOrchestrator.run({ rawPrompt: promptText, activeFile });

      // ── Confidence gate ─────────────────────────────────────────────────
      if (result.lowConfidence) {
        void vscode.window.showWarningMessage(
          `✦ PromptPilot: ${result.lowConfidence.message}`,
          'Open More Files'
        );
        return;
      }

      contextHeatmapView.show(result);
    } catch (err) {
      void vscode.window.showErrorMessage(`PromptPilot: Could not build context heatmap — ${String(err)}`);
    }
  });

  // ── PromptPilot: Index repository ─────────────────────────────────────────
  cmd('universal-ai.indexRepository', async () => {
    void vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: '✦ PromptPilot: Building repository graph...', cancellable: false },
      async () => {
        await repositoryIntelligence.initialize();
        void vscode.window.showInformationMessage(`✦ PromptPilot: Repository indexed — ${repositoryIntelligence.getFileCount()} files mapped`);
      }
    );
  });

  // ── Open panel ─────────────────────────────────────────────────────────────
  cmd('universal-ai.openPanel', async () => {
    await vscode.commands.executeCommand('workbench.view.extension.universal-ai-sidebar');
  });

  // ── Open panel and jump to a specific tab (Ctrl+8/9/0) ──────────────────
  async function openPanelTab(tabId: 'roi' | 'score' | 'pro'): Promise<void> {
    await vscode.commands.executeCommand('workbench.view.extension.universal-ai-sidebar');
    // Give the webview 120ms to mount before sending the focusTab message
    await new Promise<void>((resolve) => setTimeout(resolve, 120));
    analysisProvider()?.focusTab(tabId);
  }
  cmd('universal-ai.openPanel.roi',   () => openPanelTab('roi'));
  cmd('universal-ai.openPanel.score', () => openPanelTab('score'));
  cmd('universal-ai.openPanel.pro',   () => openPanelTab('pro'));

  // ── Open settings ──────────────────────────────────────────────────────────
  cmd('universal-ai.openSettings', () => {
    vscode.commands.executeCommand('workbench.action.openSettings', 'universal-ai');
  });

  // ── Sign in (OAuth2 PKCE browser flow) ────────────────────────────────────
  // Opens system browser → user signs in → vscode:// URI handler calls
  // auth.exchangeOtpCode() to complete PKCE exchange and store JWT.
  // This is the ONLY supported sign-in path. signInWithToken is deprecated.
  cmd('universal-ai.signIn', async () => {
    const apiUrl = (
      vscode.workspace.getConfiguration('universal-ai').get<string>('apiBaseUrl') ?? 'http://127.0.0.1:8000'
    ).trim();
    try {
      await auth.startOAuthFlow(apiUrl);
      // Non-blocking — URI handler completes the exchange when the browser redirects back
      vscode.window.showInformationMessage(
        'Browser opened. Sign in and you\'ll be authenticated automatically.',
      );
    } catch (err) {
      // P0-3 FIX: Do NOT fall back to signInWithToken (bypasses PKCE entirely).
      // Show a clear error and instruct the user to retry the browser flow.
      vscode.window.showErrorMessage(
        `Could not open browser login: ${String(err)}. ` +
        'Please check your network connection and try again.',
        'Retry'
      ).then((choice) => {
        if (choice === 'Retry') {
          void vscode.commands.executeCommand('universal-ai.signIn');
        }
      });
    }
  });

  // ── Sign in with token (DEPRECATED — backward-compat only) ────────────────
  // WARNING: Bypasses PKCE. MUST NOT be called from any auth failure or
  // re-authentication path. Kept only so existing keyboard shortcuts do not
  // break. Will be removed in next major version.
  cmd('universal-ai.signInWithToken', async () => {
    const allowDeprecated = process.env.UNIVERSAL_AI_ALLOW_TOKEN_SIGNIN === '1';
    if (!allowDeprecated) {
      void vscode.window.showWarningMessage(
        'Paste-token sign-in is disabled. Use "Sign In" for secure browser OAuth (PKCE).',
      );
      return;
    }
    logStructured('warn', 'commands', 'signInWithToken invoked — deprecated, no PKCE');
    const token = await vscode.window.showInputBox({
      prompt: '⚠️ Deprecated. Use \'Sign In\' (browser OAuth) instead. Paste token only if instructed by support.',
      password: true,
      ignoreFocusOut: true,
    });
    if (!token) { return; }

    await auth.signIn(token);
    void eventClient.reconnect?.();
    logStructured('info', 'commands', 'signInWithToken: token stored (deprecated path)');
    vscode.window.showInformationMessage('Token stored. Use Sign In (browser) for better security.');
  });

  // ── Open billing (Req 2 P0) ───────────────────────────────────────────────
  // Handles both the 'openBilling' webview message and the palette command.
  // Opens the billing page in the system browser. Optional planCode pre-selects
  // a plan (passed by webview when user clicks "Upgrade to Pro" on a specific plan).
  cmd('universal-ai.openBilling', async (...args: unknown[]) => {
    const planCode = (args[0] as string | undefined) ?? '';
    const apiUrl = (
      vscode.workspace.getConfiguration('universal-ai').get<string>('apiBaseUrl') ?? 'http://127.0.0.1:8000'
    ).trim();
    // Replace the API URL host with the web-app URL if configured separately
    const appBaseUrl = vscode.workspace.getConfiguration('universal-ai')
      .get<string>('appBaseUrl') ?? apiUrl;
    const billingUrl = planCode
      ? `${appBaseUrl.replace(/\/$/, '')}/pricing?plan=${encodeURIComponent(planCode)}`
      : `${appBaseUrl.replace(/\/$/, '')}/billing`;
    await vscode.env.openExternal(vscode.Uri.parse(billingUrl));
    logStructured('info', 'commands', 'opened billing page', { billingUrl, planCode });
  });

  // ── Sign out ───────────────────────────────────────────────────────────────
  cmd('universal-ai.signOut', async () => {
    await auth.signOut();
    eventClient.disconnect();
    vscode.window.showInformationMessage('Universal AI token cleared from OS credential manager and memory.');
  });

  // ── Optimize selection ─────────────────────────────────────────────────────
  cmd('universal-ai.optimizeSelection', async () => {
    const editor = vscode.window.activeTextEditor;
    if (!editor) {
      vscode.window.showWarningMessage('No active editor');
      return;
    }
    const selectedText = editor.document.getText(editor.selection);
    if (!selectedText) {
      vscode.window.showWarningMessage('No text selected');
      return;
    }
    analysisProvider()?.setSelectedText(selectedText);
    vscode.commands.executeCommand('universal-ai.analysisPanel.focus');
  });

  // ── Security audit log ─────────────────────────────────────────────────────
  const securityChannel = vscode.window.createOutputChannel('Universal AI — Security Audit');
  disposables.push(securityChannel);

  cmd('universal-ai.viewSecurityAuditLog', () => {
    const log = securityGuard.getAuditLog();
    securityChannel.clear();
    if (log.length === 0) {
      securityChannel.appendLine('No security events recorded yet.');
    } else {
      securityChannel.appendLine(`=== Universal AI Security Audit Log (${log.length} entries) ===\n`);
      for (const entry of log) {
        const findings = entry.findings
          .map((f) => `  [${f.severity.toUpperCase()}] ${f.type}: ${f.description}`)
          .join('\n');
        securityChannel.appendLine(
          `[${entry.ts}] ${entry.severity.toUpperCase()} — ${entry.event} | blocked=${entry.blocked}` +
          (entry.promptPrefix ? `\n  prompt: ${entry.promptPrefix}` : '') +
          (entry.tokenCount   ? `\n  tokens: ${entry.tokenCount}`   : '') +
          (findings           ? `\n${findings}` : '') + '\n'
        );
      }
    }
    securityChannel.show();
  });

  // ── Phase 1: Send to AI Tool (One-Click Send) ────────────────────────────────
  cmd('universal-ai.sendToClaude', async () => {
    const optimized = useStore.getState().currentAnalysis?.optimizedPrompt;
    if (!optimized) {
      void vscode.window.showWarningMessage('PromptPilot: No optimized prompt ready. Run optimization first.');
      return;
    }
    const result = await aiToolSender.send(optimized, 'claude');
    logStructured('info', 'commands', 'sendToClaude', { method: result.method });
  });

  cmd('universal-ai.sendToChat', async () => {
    const optimized = useStore.getState().currentAnalysis?.optimizedPrompt;
    if (!optimized) {
      void vscode.window.showWarningMessage('PromptPilot: No optimized prompt ready. Run optimization first.');
      return;
    }
    const result = await aiToolSender.send(optimized);
    logStructured('info', 'commands', 'sendToChat', { target: result.target });
  });

  // ── Phase 1: View Task Success Report ──────────────────────────────────────
  cmd('universal-ai.viewTaskSuccessReport', () => {
    const history = useStore.getState().taskSuccessHistory;
    if (history.length === 0) {
      void vscode.window.showInformationMessage(
        'PromptPilot: No task success data yet. Send an optimized prompt and complete the task to see your report.',
      );
      return;
    }
    const latest = history[0];
    const lines = [
      `Task Success Report (${new Date(latest.ts).toLocaleTimeString()})`,
      `Overall: ${latest.successPct}%`,
      latest.errorsCleared      ? '✓ Compiler errors cleared'      : '✗ Compiler errors remain',
      latest.testsPassed === true  ? '✓ Tests passed'
        : latest.testsPassed === false ? '✗ Tests failed' : '— No tests detected',
      latest.buildSucceeded === true  ? '✓ Build succeeded'
        : latest.buildSucceeded === false ? '✗ Build failed' : '— No build detected',
      latest.oneRequest ? '✓ Completed in 1 AI request' : '⚠ Required retry',
      `Saved: $${latest.costSavedUsd.toFixed(4)}`,
      `Context: ${latest.filesAnalyzed} files analyzed`,
    ];
    const channel = vscode.window.createOutputChannel('PromptPilot — Task Success');
    channel.clear();
    for (const line of lines) { channel.appendLine(line); }
    channel.show();
    disposables.push(channel);
  });

  // ── Phase 1: Detect AI tools + init TaskSuccessMonitor on activation ───────
  // Run detection now so the first One-Click Send has no delay
  aiToolSender.detect();

  // ── Refresh auth state in webview ───────────────────────────────────────────
  // Listen for auth changes and notify webview.
  // Also handles 'openBilling' messages from the webview panel (Req 2 P0).
  disposables.push(
    auth.onAuthChange((_event) => {
      analysisProvider()?.notifyAuthStateChanged(auth.isAuthenticated());
    })
  );

  // Return a single disposable that clears everything
  return vscode.Disposable.from(...disposables);
}
