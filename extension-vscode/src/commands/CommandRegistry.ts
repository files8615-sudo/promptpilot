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

export interface CommandDeps {
  context: vscode.ExtensionContext;
  auth: AuthService;
  /** Nullable — provider registered separately after commands */
  analysisProvider: () => AnalysisPanelProvider | null;
}

export function registerCommands(deps: CommandDeps): vscode.Disposable {
  const { auth, analysisProvider } = deps;
  const disposables: vscode.Disposable[] = [];

  function cmd(id: string, handler: (...args: unknown[]) => unknown): void {
    disposables.push(vscode.commands.registerCommand(id, handler));
  }

  // ── Open panel ─────────────────────────────────────────────────────────────
  cmd('universal-ai.openPanel', async () => {
    await vscode.commands.executeCommand('workbench.view.extension.universal-ai-sidebar');
  });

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

  // ── Refresh auth state in webview ─────────────────────────────────────────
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
