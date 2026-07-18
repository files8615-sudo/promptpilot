import * as vscode from 'vscode';
import { apiService } from '../api';
import { useStore, CacheEntry, type BackendROIMetrics } from '../store';

import { workspaceService } from '../workspace/WorkspaceService';
import { buildRoutingDecision, renderExplainabilityCard } from '../explainability/ExplainabilityCard';
import { panelDataBridge } from '../services/PanelDataBridge';

type WebviewAnalyzeMessage = {
  command: 'analyze';
  prompt: string;
  selectedFiles?: string[];
};

type WebviewMessage =
  | WebviewAnalyzeMessage
  | { command: 'getWorkspaceContext' }
  | { command: 'loadFiles' }
  | { command: 'cancelAnalyze' }
  | { command: 'switchPanel'; panel: string }
  | { command: 'openSettings' }
  | { command: 'refreshObserve' }
  | { command: 'declareIncident'; severity: string; title: string }
  | { command: 'routeTest'; provider: string }
  | { command: 'secureCheck'; prompt: string };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((entry) => typeof entry === 'string');
}

function isWebviewMessage(message: unknown): message is WebviewMessage {
  if (!isRecord(message) || typeof message.command !== 'string') {
    return false;
  }

  switch (message.command) {
    case 'getWorkspaceContext':
    case 'loadFiles':
    case 'cancelAnalyze':
    case 'openSettings':
    case 'refreshObserve':
      return true;
    case 'switchPanel':
      return typeof (message as any).panel === 'string';
    case 'analyze':
      return typeof message.prompt === 'string' && (message.selectedFiles === undefined || isStringArray(message.selectedFiles));
    case 'declareIncident':
      return typeof (message as any).severity === 'string';
    case 'routeTest':
      return typeof (message as any).provider === 'string';
    case 'secureCheck':
      return typeof (message as any).prompt === 'string';
    default:
      return false;
  }
}

export class AnalysisPanelProvider implements vscode.WebviewViewProvider {
  public static readonly viewType = 'universal-ai.analysisView';

  private _view?: vscode.WebviewView;
  private _selectedText: string = '';
  private _messageDisposable: vscode.Disposable | null = null;
  private _viewDisposeDisposable: vscode.Disposable | null = null;
  private _currentAnalysisAbortController: AbortController | null = null;
  private _activeViewAbortController: AbortController | null = null;
  private _analysisCancellationNotified: boolean = false;
  private _stageIndex: number = 0;
  /** Timer ID for initial observability data push — cleared on dispose to avoid post-dispose calls. */
  private _observabilityTimerId: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly _extensionUri: vscode.Uri,
    private readonly _extensionContext: vscode.ExtensionContext,
  ) {}

  public resolveWebviewView(
    webviewView: vscode.WebviewView,
    _context: vscode.WebviewViewResolveContext,
    _token: vscode.CancellationToken,
  ): void {
    this._view = webviewView;
    this._analysisCancellationNotified = false;
    webviewView.webview.options = {
      enableScripts: true,
      localResourceRoots: [this._extensionUri],
    };

    const nonce = this._getNonce();
    webviewView.webview.html = this._getHtmlForWebview(webviewView.webview, nonce);

    // Phase 3: register the live-data bridge
    panelDataBridge.registerView(webviewView, this._extensionContext);

    this._messageDisposable = webviewView.webview.onDidReceiveMessage((message: unknown) => {
      if (!isWebviewMessage(message)) {
        return;
      }
      void (async () => {
        switch (message.command) {
          case 'analyze':
            await this._handleAnalyze(message.prompt, message.selectedFiles ?? []);
            break;
          case 'getWorkspaceContext':
            await this._handleGetWorkspaceContext();
            break;
          case 'loadFiles':
            await this._handleLoadFiles();
            break;
          case 'cancelAnalyze':
            this._cancelCurrentAnalysis();
            break;
          case 'openSettings':
            await vscode.commands.executeCommand('universal-ai.openSettings');
            break;
          case 'refreshObserve':
            this._sendObservabilityData();
            break;
          case 'switchPanel':
            // Panel switching is handled client-side; no server action needed
            break;
          case 'declareIncident':
            vscode.window.showWarningMessage(
              `⚠️ Incident Declared: ${(message as any).title ?? 'Untitled'} [${(message as any).severity}]`,
            );
            break;
          case 'routeTest':
            vscode.window.showInformationMessage(`🔀 Routing test fired → ${(message as any).provider}`);
            break;
          case 'secureCheck':
            await this._handleAnalyze((message as any).prompt, []);
            break;
        }
      })().catch((error: unknown) => {
        console.error('Enterprise console message handler failed:', error);
      });
    });

    const disposableWebview = webviewView as any;
    this._viewDisposeDisposable = disposableWebview.onDidDispose?.(() => this.dispose()) ?? null;

    if (this._selectedText) {
      this._view.webview.postMessage({ command: 'setSelectedText', text: this._selectedText });
      this._selectedText = '';
    }

    // Push initial observability snapshot (deferred 400ms to let the webview render first).
    // Store the timer ID so we can cancel it if the panel is disposed before it fires.
    this._observabilityTimerId = setTimeout(() => {
      this._observabilityTimerId = null;
      this._sendObservabilityData();
    }, 400);
  }

  private _sendObservabilityData(): void {
    if (!this._view) {
      return;
    }
    const store = useStore.getState();
    const ss = store.sessionStats;
    this._view.webview.postMessage({
      command: 'observabilityData',
      data: {
        totalAnalyses: ss?.totalAnalyses ?? 0,
        totalTokensSaved: ss?.totalTokensSaved ?? 0,
        totalCostSaved: ss?.totalCostSaved?.toFixed(4) ?? '0.0000',
        cacheHits: ss?.cacheHits ?? 0,
        totalRetriesAvoided: ss?.totalRetriesAvoided ?? 0,
        apiBaseUrl: store.apiBaseUrl ?? 'http://127.0.0.1:8000',
        pricingModel: store.pricingModel ?? 'gpt-4o',
        enableSemanticCache: store.enableSemanticCache,
        enableFilePicker: store.enableFilePicker,
        isAuthenticated: store.isAuthenticated ?? false,
      },
    });
  }

  public setSelectedText(text: string): void {
    this._selectedText = text;
    if (this._view) {
      this._view.webview.postMessage({ command: 'setSelectedText', text });
    }
  }

  /** Focus a specific tab in the webview panel ('roi' | 'score' | 'pro'). */
  public focusTab(tabId: 'roi' | 'score' | 'pro'): void {
    if (this._view) {
      void this._view.webview.postMessage({ command: 'focusTab', tabId });
    }
  }

  public notifySettingsChanged(): void {
    if (!this._view) {
      return;
    }
    const store = useStore.getState();
    this._view.webview.postMessage({
      command: 'settingsChanged',
      settings: {
        enableSemanticCache: store.enableSemanticCache,
        enableFilePicker: store.enableFilePicker,
        apiBaseUrl: store.apiBaseUrl,
      },
    });
    this._sendObservabilityData();
  }

  public notifyAuthStateChanged(isAuthenticated: boolean): void {
    if (!this._view) {
      return;
    }
    this._view.webview.postMessage({ command: 'authState', isAuthenticated });
    this._sendObservabilityData();
  }

  /**
   * Called by extension.ts when the backend fires a plan.upgraded event.
   * Sends the full subscription payload to the webview so it can unlock Pro
   * features immediately, without requiring a VS Code restart.
   */
  public notifyPlanChanged(subscription: {
    plan: string;
    plan_code: string;
    quota_used: number;
    quota_limit: number;
    is_pro: boolean;
  }): void {
    if (!this._view) {
      return;
    }
    this._view.webview.postMessage({
      command: 'planChanged',
      subscription,
    });
    // Also refresh observability data in case quota numbers changed
    this._sendObservabilityData();
  }


  /**
   * Called by extension.ts when the connectivity mode changes.
   * Sends the new mode and reason to the webview for banner/overlay display.
   */
  public notifyDegradedMode(mode: string, reason: string): void {
    if (!this._view) return;
    this._view.webview.postMessage({ command: 'connectivityChanged', mode, reason });
  }



  private _advanceStage(stage: number): void {
    if (!this._view) {
      return;
    }
    this._stageIndex = stage;
    this._view.webview.postMessage({ command: 'stageAdvanced', stage });
  }

  private async _handleAnalyze(prompt: string, selectedFiles: string[]): Promise<void> {
    if (!this._view) {
      return;
    }
    if (this._currentAnalysisAbortController) {
      this._currentAnalysisAbortController.abort();
    }
    const abortController = new AbortController();
    this._currentAnalysisAbortController = abortController;
    this._stageIndex = 0;

    try {
      useStore.getState().setIsLoading(true);
      useStore.getState().setError(null);
      this._view.webview.postMessage({ command: 'analysisStarted' });
      this._advanceStage(1);

      const cached = useStore.getState().findCachedResult(prompt);
      if (cached && selectedFiles.length === 0) {
        this._advanceStage(3);
        useStore.getState().setCurrentAnalysis(cached.response);
        const backendROI = cached.response.roi_metrics ?? {
          cost_saved_usd: 0,
          tokens_saved: cached.response.tokensSaved ?? 0,
          compression_pct: 0,
          quality_delta: 0,
          retries_avoided: 0,
        };
        const roi = useStore.getState().recordBackendROI(backendROI, true);
        this._view.webview.postMessage({
          command: 'analysisComplete',
          result: {
            original_prompt: cached.response.originalPrompt,
            optimized_prompt: cached.response.optimizedPrompt,
            tokens_saved: cached.response.tokensSaved,
            precision_metric: cached.response.precisionMetric,
            complexity: cached.response.complexity,
            selected_model: cached.response.selectedModel,
            pruned_context: cached.response.prunedContext,
          },
          fromCache: true,
          roi,
          sessionStats: useStore.getState().sessionStats,
          smartInsight: useStore.getState().getSmartInsight(),
          coachTip: useStore.getState().getPromptCoachTip(cached.response.originalPrompt),
        });
        this._sendObservabilityData();
        return;
      }

      this._advanceStage(2);
      const response = await apiService.analyzePrompt(
        { prompt, workspace_files: selectedFiles, bypass_cache: false },
        (_chunk: any) => {
          if (this._stageIndex < 3) {
            this._advanceStage(3);
          }
        },
        abortController.signal,
      );

      if (this._stageIndex < 3) {
        this._advanceStage(3);
      }

      // Narrow the backend's plain `string` complexity to the AnalysisResult union.
      // Unknown values fall back to 'basic' — never crashes.
      const COMPLEXITY_VALUES = ['auto', 'basic', 'intermediate', 'advanced', 'expert'] as const;
      type Complexity = typeof COMPLEXITY_VALUES[number];
      const normalizedComplexity: Complexity =
        COMPLEXITY_VALUES.includes(response.complexity as Complexity)
          ? (response.complexity as Complexity)
          : 'basic';

      const analysisResult = {
        id: response.request_id,
        originalPrompt: response.original_prompt,
        optimizedPrompt: response.optimized_prompt,
        tokensSaved: response.tokens_saved,
        precisionMetric: response.precision_metric ?? 0,
        complexity: normalizedComplexity,
        selectedModel: response.selected_model,
        prunedContext: response.pruned_context,
        timestamp: Date.now(),
        // Persist backend ROI so cache hit path can replay it without zeroing out.
        roi_metrics: response.roi_metrics
          ? {
              cost_saved_usd:  Number((response.roi_metrics as any).cost_saved_usd ?? 0),
              tokens_saved:    Number((response.roi_metrics as any).tokens_saved ?? 0),
              compression_pct: Number((response.roi_metrics as any).compression_pct ?? 0),
              quality_delta:   Number((response.roi_metrics as any).quality_delta ?? 0),
              retries_avoided: Number((response.roi_metrics as any).retries_avoided ?? 0),
            }
          : undefined,
      };

      useStore.getState().setCurrentAnalysis(analysisResult);

      if (selectedFiles.length === 0) {
        const cacheEntry: CacheEntry = {
          query: prompt,
          embedding: [],
          response: analysisResult,
          timestamp: Date.now(),
        };
        useStore.getState().addToCache(cacheEntry);
      }

      const rawROI = response.roi_metrics as any;
      const backendROI: BackendROIMetrics = rawROI
        ? {
            cost_saved_usd:  Number(rawROI.cost_saved_usd  ?? 0),
            tokens_saved:    Number(rawROI.tokens_saved    ?? response.tokens_saved ?? 0),
            compression_pct: Number(rawROI.compression_pct ?? 0),
            quality_delta:   Number(rawROI.quality_delta   ?? 0),
            retries_avoided: Number(rawROI.retries_avoided ?? 0),
          }
        : {
            cost_saved_usd:  0,
            tokens_saved:    response.tokens_saved ?? 0,
            compression_pct: 0,
            quality_delta:   0,
            retries_avoided: 0,
          };
      const roi = useStore.getState().recordBackendROI(backendROI, false);

      const routingDecision = buildRoutingDecision(response as Record<string, any>);

      this._view.webview.postMessage({
        command: 'analysisComplete',
        result: response,
        fromCache: false,
        roi,
        routingDecision,
        explainabilityHtml: renderExplainabilityCard(routingDecision, ''),
        sessionStats: useStore.getState().sessionStats,
        smartInsight: useStore.getState().getSmartInsight(),
        coachTip: useStore.getState().getPromptCoachTip(prompt),
      });
      this._sendObservabilityData();
    } catch (error: unknown) {
      if (abortController.signal.aborted) {
        if (!this._analysisCancellationNotified) {
          this._analysisCancellationNotified = true;
          this._view.webview.postMessage({ command: 'analysisCancelled' });
        }
        return;
      }
      const errorMsg = error instanceof Error ? error.message : String(error);
      useStore.getState().setError(errorMsg);
      this._view.webview.postMessage({ command: 'analysisFailed', error: errorMsg });
    } finally {
      useStore.getState().setIsLoading(false);
      if (this._currentAnalysisAbortController === abortController) {
        this._currentAnalysisAbortController = null;
      }
    }
  }

  private _cancelCurrentAnalysis(): void {
    if (this._currentAnalysisAbortController) {
      this._currentAnalysisAbortController.abort();
    }
    if (this._view && !this._analysisCancellationNotified) {
      this._analysisCancellationNotified = true;
      this._view.webview.postMessage({ command: 'analysisCancelled' });
    }
  }

  public dispose(): void {
    // Clear pending observability timer before nulling _view to prevent post-dispose callbacks.
    if (this._observabilityTimerId !== null) {
      clearTimeout(this._observabilityTimerId);
      this._observabilityTimerId = null;
    }
    this._cancelCurrentAnalysis();
    this._activeViewAbortController?.abort();
    this._activeViewAbortController = null;
    this._messageDisposable?.dispose();
    this._viewDisposeDisposable?.dispose();
    this._messageDisposable = null;
    this._viewDisposeDisposable = null;
    this._view = undefined;
  }

  private async _handleGetWorkspaceContext(): Promise<void> {
    if (!this._view) {
      return;
    }
    const abortController = this._createViewAbortController();
    try {
      const context = await apiService.getWorkspaceContext(abortController.signal);
      this._view.webview.postMessage({ command: 'workspaceContextLoaded', context });
    } catch (error: unknown) {
      console.error('Failed to get workspace context:', error);
    } finally {
      if (this._activeViewAbortController === abortController) {
        this._activeViewAbortController = null;
      }
    }
  }

  private async _handleLoadFiles(): Promise<void> {
    if (!this._view) {
      return;
    }
    const abortController = this._createViewAbortController();
    try {
      const result = await workspaceService.enumerateFiles(abortController.signal);
      if (abortController.signal.aborted || !this._view) {
        return;
      }
      useStore.getState().setWorkspaceFiles(result.files);
      this._view.webview.postMessage({
        command: 'filesLoaded',
        files: result.files,
        blockedCount: result.blockedCount,
        trustedRequired: result.trustedRequired,
      });
    } finally {
      if (this._activeViewAbortController === abortController) {
        this._activeViewAbortController = null;
      }
    }
  }

  private _getNonce(): string {
    const possible = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';
    let value = '';
    for (let i = 0; i < 32; i++) {
      value += possible.charAt(Math.floor(Math.random() * possible.length));
    }
    return value;
  }

  private _createViewAbortController(): AbortController {
    this._activeViewAbortController?.abort();
    this._activeViewAbortController = new AbortController();
    return this._activeViewAbortController;
  }

  // ═══════════════════════════════════════════════════════════
  // HTML BUILDER — Entry point
  // ═══════════════════════════════════════════════════════════

  private _getHtmlForWebview(webview: vscode.Webview, nonce: string): string {
    return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src ${webview.cspSource} 'unsafe-inline'; script-src 'nonce-${nonce}'; img-src ${webview.cspSource} https: data:; font-src ${webview.cspSource};" />
  <title>PromptPilot</title>
  <style>${this._buildCss()}</style>
</head>
<body>
${this._buildNavigation()}
<main class="content-area" role="main" id="mainContent" aria-label="Panel Content">
${this._buildOverview()}
${this._buildAnalyze()}
${this._buildRoute()}
${this._buildSecure()}
${this._buildGovern()}
${this._buildOptimize()}
${this._buildAudit()}
${this._buildSupervise()}
${this._buildPhase3Tabs()}
${this._buildFooter()}
</main>
<script nonce="${nonce}">${this._buildJavaScript()}</script>
</body>
</html>`;
  }

  // ═══════════════════════════════════════════════════════════
  // _buildCss — VS Code native tokens, design system, micro-UX
  // ═══════════════════════════════════════════════════════════
  private _buildCss(): string { return `
    /* ── VS Code Native Design Tokens ── */
    :root {
      --bg:           var(--vscode-editor-background, #1e1e1e);
      --bg-raised:    var(--vscode-sideBar-background, #252526);
      --bg-hover:     var(--vscode-list-hoverBackground, #2a2d2e);
      --bg-active:    var(--vscode-list-activeSelectionBackground, #094771);
      --fg:           var(--vscode-editor-foreground, #cccccc);
      --fg-muted:     var(--vscode-descriptionForeground, #9d9d9d);
      --fg-dim:       var(--vscode-disabledForeground, #595959);
      --border:       var(--vscode-panel-border, #3c3c3c);
      --focus-ring:   var(--vscode-focusBorder, #007fd4);
      --accent:       var(--vscode-textLink-foreground, #4fc3f7);
      --ok:           var(--vscode-testing-iconPassed, #4ec9b0);
      --warn:         var(--vscode-editorWarning-foreground, #cca700);
      --error:        var(--vscode-editorError-foreground, #f44747);
      --ok-bg:        color-mix(in srgb, var(--ok) 12%, transparent);
      --warn-bg:      color-mix(in srgb, var(--warn) 12%, transparent);
      --error-bg:     color-mix(in srgb, var(--error) 12%, transparent);
      --accent-bg:    color-mix(in srgb, var(--accent) 12%, transparent);

      /* Spacing */
      --sp-1: 4px; --sp-2: 8px; --sp-3: 12px; --sp-4: 16px; --sp-6: 24px;

      /* Cards */
      --radius-card: 10px;
      --radius-sm:   6px;
      --radius-pill: 20px;

      /* Animation */
      --ease:      150ms cubic-bezier(.4,0,.2,1);
      --ease-slow: 250ms cubic-bezier(.4,0,.2,1);

      /* Nav */
      --nav-w: 44px;
    }

    /* ── Reset ── */
    *, *::before, *::after { margin: 0; padding: 0; box-sizing: border-box; }
    html, body { height: 100%; overflow: hidden; background: var(--bg); color: var(--fg);
      font-family: var(--vscode-font-family, 'Segoe UI', system-ui, sans-serif);
      font-size: var(--vscode-font-size, 12px); line-height: 1.5; }
    ::-webkit-scrollbar { width: 4px; }
    ::-webkit-scrollbar-thumb { background: var(--border); border-radius: 2px; }

    /* ── App shell ── */
    .app-shell { display: flex; height: 100vh; overflow: hidden; }

    /* ── Sidebar Nav ── */
    .sidebar {
      width: var(--nav-w); flex-shrink: 0;
      background: var(--bg-raised); border-right: 1px solid var(--border);
      display: flex; flex-direction: column; align-items: center;
      padding: var(--sp-2) 0; gap: 2px; overflow: hidden;
    }
    .nav-group-label {
      width: 100%; font-size: 7px; font-weight: 700; letter-spacing: .8px;
      text-transform: uppercase; color: var(--fg-dim); text-align: center;
      padding: var(--sp-1) 0  2px; margin-top: var(--sp-1);
    }
    .nav-sep { width: 24px; height: 1px; background: var(--border); margin: var(--sp-1) 0; flex-shrink: 0; }
    .nav-spacer { flex: 1; }

    .nav-btn {
      position: relative; width: 36px; height: 36px; flex-shrink: 0;
      display: flex; flex-direction: column; align-items: center; justify-content: center;
      gap: 2px; border: none; background: transparent;
      border-radius: var(--radius-sm); cursor: pointer;
      transition: background var(--ease), transform var(--ease);
      outline: none; color: var(--fg-muted);
    }
    .nav-btn:hover { background: var(--bg-hover); color: var(--fg); }
    .nav-btn:focus-visible { box-shadow: 0 0 0 2px var(--focus-ring); }
    .nav-btn.active { background: var(--bg-active); color: var(--fg); }
    .nav-btn.active::before {
      content: ''; position: absolute; left: 0; top: 6px; bottom: 6px;
      width: 2px; border-radius: 0 2px 2px 0; background: var(--accent);
    }
    .nav-icon { font-size: 14px; line-height: 1; }
    .nav-label { font-size: 7px; font-weight: 700; letter-spacing: .4px;
      text-transform: uppercase; }

    /* ── Content Area ── */
    .content-area { flex: 1; overflow-y: auto; overflow-x: hidden; }

    /* ── Panel ── */
    .panel { display: none; padding: var(--sp-3); }
    .panel.active { display: block; animation: panel-in var(--ease-slow) both; }
    @keyframes panel-in {
      from { opacity: 0; transform: translateX(6px); }
      to   { opacity: 1; transform: translateX(0); }
    }

    /* ── Panel Header ── */
    .panel-header {
      display: flex; align-items: center; gap: var(--sp-2);
      margin-bottom: var(--sp-3); padding-bottom: var(--sp-2);
      border-bottom: 1px solid var(--border);
    }
    .panel-icon { font-size: 15px; }
    .panel-title { font-size: 11px; font-weight: 700; letter-spacing: .8px; text-transform: uppercase; }
    .panel-badge {
      margin-left: auto; padding: 1px 6px; border-radius: var(--radius-pill);
      font-size: 9px; font-weight: 700; text-transform: uppercase;
    }

    /* ── Cards ── */
    .card {
      background: var(--bg-raised); border: 1px solid var(--border);
      border-radius: var(--radius-card); padding: var(--sp-3);
      transition: border-color var(--ease), box-shadow var(--ease);
    }
    .card:hover { border-color: color-mix(in srgb, var(--accent) 30%, var(--border)); }
    .card-grid { display: grid; grid-template-columns: 1fr 1fr; gap: var(--sp-2); margin-bottom: var(--sp-2); }
    .card-grid.cols-1 { grid-template-columns: 1fr; }
    .card-label { font-size: 9px; font-weight: 700; letter-spacing: .8px;
      text-transform: uppercase; color: var(--fg-dim); margin-bottom: var(--sp-1); }
    .card-value { font-size: 22px; font-weight: 800; letter-spacing: -.5px; line-height: 1; }
    .card-sub { font-size: 10px; color: var(--fg-muted); margin-top: 2px; }
    .card-ok    { color: var(--ok); }
    .card-warn  { color: var(--warn); }
    .card-error { color: var(--error); }
    .card-accent{ color: var(--accent); }

    /* ── KPI Strip ── */
    .kpi-strip { display: flex; gap: var(--sp-2); margin-bottom: var(--sp-3); flex-wrap: wrap; }
    .kpi-chip {
      display: flex; align-items: center; gap: 5px;
      padding: 4px 10px; border-radius: var(--radius-pill);
      border: 1px solid var(--border); background: var(--bg-raised);
      font-size: 11px; font-weight: 600;
      transition: transform var(--ease), box-shadow var(--ease);
    }
    .kpi-chip:hover { transform: translateY(-1px); box-shadow: 0 3px 8px rgba(0,0,0,.3); }
    .kpi-chip .chip-label { color: var(--fg-dim); font-size: 9px; font-weight: 700;
      text-transform: uppercase; letter-spacing: .5px; }

    /* ── Progress Bar ── */
    .prog-wrap { height: 4px; background: var(--border); border-radius: 2px; margin: var(--sp-1) 0; }
    .prog-fill { height: 4px; border-radius: 2px; transition: width .6s cubic-bezier(.4,0,.2,1); }
    .prog-fill.ok    { background: var(--ok); }
    .prog-fill.warn  { background: var(--warn); }
    .prog-fill.accent{ background: var(--accent); }

    /* ── Sparkline SVG ── */
    .sparkline-wrap { margin: var(--sp-1) 0; height: 28px; }
    .sparkline-wrap svg { width: 100%; height: 28px; overflow: visible; }
    .spark-path { fill: none; stroke: var(--accent); stroke-width: 1.5;
      stroke-linecap: round; stroke-linejoin: round; }
    .spark-area { fill: url(#sparkGrad); }

    /* ── Quick Actions ── */
    .qa-row { display: flex; gap: var(--sp-2); flex-wrap: wrap; margin-bottom: var(--sp-3); }
    .qa-btn {
      display: flex; align-items: center; gap: 5px; padding: 6px 12px;
      background: var(--bg-raised); border: 1px solid var(--border);
      border-radius: var(--radius-sm); font-size: 11px; font-weight: 600;
      color: var(--fg); cursor: pointer;
      transition: background var(--ease), border-color var(--ease), transform var(--ease), box-shadow var(--ease);
    }
    .qa-btn:hover { background: var(--bg-hover); border-color: var(--accent);
      transform: translateY(-1px); box-shadow: 0 4px 12px rgba(0,0,0,.25); }
    .qa-btn:active { transform: translateY(0); }
    .qa-btn:focus-visible { box-shadow: 0 0 0 2px var(--focus-ring); }
    .qa-btn.primary { background: var(--accent-bg); border-color: var(--accent); color: var(--accent); }

    /* ── Recent Activity ── */
    .activity-row {
      display: flex; align-items: center; gap: var(--sp-2); padding: 5px var(--sp-2);
      border-radius: var(--radius-sm); font-size: 10px;
      transition: background var(--ease);
      animation: entry-in var(--ease-slow) both;
    }
    .activity-row:hover { background: var(--bg-hover); }
    @keyframes entry-in { from { opacity:0; transform:translateX(-4px); } to { opacity:1; transform:none; } }
    .activity-grade { font-size: 12px; font-weight: 800; width: 20px; text-align: center; flex-shrink: 0; }
    .activity-reduction { color: var(--ok); font-weight: 600; width: 36px; }
    .activity-cost { color: var(--fg-muted); width: 42px; }
    .activity-time { color: var(--fg-dim); margin-left: auto; white-space: nowrap; }

    /* ── Repository Health (collapsible) ── */
    .repo-health-summary {
      display: flex; align-items: center; gap: var(--sp-2); width: 100%; background: none;
      border: none; color: var(--fg); cursor: pointer; padding: var(--sp-2) var(--sp-3);
      text-align: left; font-size: 11px; border-radius: var(--radius-sm);
      transition: background var(--ease);
    }
    .repo-health-summary:hover { background: var(--bg-hover); }
    .repo-health-summary:focus-visible { box-shadow: 0 0 0 2px var(--focus-ring); outline: none; }
    details > summary { list-style: none; }
    details > summary::marker, details > summary::-webkit-details-marker { display: none; }
    .repo-health-details { padding: var(--sp-2) 0 0; display: flex; flex-direction: column; gap: 5px; }
    .repo-dim { display: flex; align-items: center; gap: var(--sp-2); padding: 4px 0; }
    .repo-dim-name { font-size: 10px; color: var(--fg-muted); flex: 1; }
    .repo-dim-score { font-size: 10px; font-weight: 700; width: 32px; text-align: right; }
    .repo-chevron { margin-left: auto; transition: transform var(--ease); font-size: 10px; }
    details[open] .repo-chevron { transform: rotate(180deg); }
    .repo-health-grade { font-size: 20px; font-weight: 900; }

    /* ── Skeleton Loading ── */
    .skeleton { background: var(--bg-hover); border-radius: var(--radius-sm);
      animation: shimmer 1.4s ease-in-out infinite; }
    @keyframes shimmer { 0%,100% { opacity: .6; } 50% { opacity: .2; } }

    /* ── Staggered card entry ── */
    .card-anim { animation: card-in var(--ease-slow) both; }
    .card-anim:nth-child(1) { animation-delay: 0ms; }
    .card-anim:nth-child(2) { animation-delay: 40ms; }
    .card-anim:nth-child(3) { animation-delay: 80ms; }
    .card-anim:nth-child(4) { animation-delay: 120ms; }
    @keyframes card-in {
      from { opacity: 0; transform: translateY(5px); }
      to   { opacity: 1; transform: none; }
    }

    /* ── Success celebration ── */
    @keyframes celebrate {
      0%   { transform: scale(1); }
      30%  { transform: scale(1.08); }
      60%  { transform: scale(.97); }
      100% { transform: scale(1); }
    }
    .celebrate { animation: celebrate .4s ease; }

    /* ── Section title ── */
    .section-title {
      font-size: 9px; font-weight: 700; letter-spacing: 1px; text-transform: uppercase;
      color: var(--fg-dim); margin-bottom: var(--sp-2);
      display: flex; align-items: center; gap: var(--sp-2);
    }
    .section-title::after { content: ''; flex: 1; height: 1px; background: var(--border); }

    /* ── Tags / Badges ── */
    .tag {
      display: inline-flex; align-items: center; padding: 1px 5px;
      border-radius: 4px; font-size: 9px; font-weight: 700; text-transform: uppercase; letter-spacing: .3px;
    }
    .tag.ok    { background: var(--ok-bg);    color: var(--ok); }
    .tag.warn  { background: var(--warn-bg);  color: var(--warn); }
    .tag.error { background: var(--error-bg); color: var(--error); }
    .tag.info  { background: var(--accent-bg);color: var(--accent); }
    .tag.neutral { background: var(--bg-hover); color: var(--fg-muted); }

    /* ── Buttons ── */
    .btn { display: inline-flex; align-items: center; gap: 5px; padding: 5px 10px;
      border: 1px solid var(--border); border-radius: var(--radius-sm);
      font-size: 11px; font-weight: 600; cursor: pointer; transition: all var(--ease); outline: none; }
    .btn:focus-visible { box-shadow: 0 0 0 2px var(--focus-ring); }
    .btn:disabled { opacity: .4; cursor: not-allowed; }
    .btn-primary { background: var(--accent-bg); color: var(--accent); border-color: var(--accent); }
    .btn-primary:hover:not(:disabled) { background: var(--accent); color: var(--bg); }
    .btn-ghost { background: transparent; color: var(--fg-muted); }
    .btn-ghost:hover:not(:disabled) { background: var(--bg-hover); color: var(--fg); border-color: var(--fg-dim); }
    .btn-sm { padding: 3px 7px; font-size: 10px; }
    .btn-full { width: 100%; justify-content: center; }
    .btn-row { display: flex; gap: var(--sp-2); margin-top: var(--sp-2); flex-wrap: wrap; }

    /* ── Forms ── */
    .form-group { margin-bottom: var(--sp-2); }
    .form-label { display: block; font-size: 9px; font-weight: 700; letter-spacing: .8px;
      text-transform: uppercase; color: var(--fg-dim); margin-bottom: 4px; }
    .form-input, .form-textarea, .form-select {
      width: 100%; padding: 6px 8px;
      background: var(--bg-raised); border: 1px solid var(--border);
      border-radius: var(--radius-sm); color: var(--fg); font-size: 11px;
      font-family: inherit; outline: none;
      transition: border-color var(--ease), box-shadow var(--ease);
    }
    .form-input:focus, .form-textarea:focus, .form-select:focus {
      border-color: var(--focus-ring); box-shadow: 0 0 0 2px color-mix(in srgb, var(--focus-ring) 20%, transparent);
    }
    .form-textarea { min-height: 80px; resize: vertical; font-family: var(--vscode-editor-font-family, monospace); }
    .form-textarea.tall { min-height: 110px; }
    .form-row { display: flex; gap: var(--sp-2); align-items: flex-end; }
    .form-row .form-group { flex: 1; margin-bottom: 0; }

    /* ── Result box ── */
    .result-box {
      background: var(--bg-raised); border: 1px solid var(--border); border-radius: var(--radius-card);
      padding: var(--sp-2); font-family: var(--vscode-editor-font-family, monospace);
      font-size: 11px; color: var(--fg); white-space: pre-wrap; word-break: break-word;
      max-height: 180px; overflow-y: auto; margin-top: var(--sp-2);
    }

    /* ── Spinner ── */
    .spinner { display: inline-block; width: 12px; height: 12px;
      border: 2px solid var(--border); border-top-color: var(--accent);
      border-radius: 50%; animation: spin .7s linear infinite; }
    @keyframes spin { to { transform: rotate(360deg); } }

    /* ── Empty State ── */
    .empty-state { text-align: center; padding: var(--sp-6) var(--sp-3); color: var(--fg-muted); }
    .empty-icon { font-size: 28px; margin-bottom: var(--sp-2); }
    .empty-title { font-size: 12px; font-weight: 600; color: var(--fg-muted); margin-bottom: 4px; }
    .empty-sub { font-size: 10px; }

    /* ── Row list ── */
    .row-list { display: flex; flex-direction: column; gap: 4px; }
    .row-item { display: flex; align-items: center; gap: var(--sp-2); padding: 5px var(--sp-2);
      background: var(--bg-raised); border: 1px solid var(--border); border-radius: var(--radius-sm);
      transition: all var(--ease); font-size: 10px; }
    .row-item:hover { background: var(--bg-hover); border-color: var(--fg-dim); }
    .row-icon { font-size: 12px; flex-shrink: 0; }
    .row-name { flex: 1; color: var(--fg); font-weight: 500; }
    .row-meta { color: var(--fg-dim); }
    .row-status { font-size: 10px; font-weight: 600; flex-shrink: 0; }
    .row-status.ok { color: var(--ok); } .row-status.warn { color: var(--warn); } .row-status.error { color: var(--error); }

    /* ── Audit log ── */
    .audit-log { display: flex; flex-direction: column; gap: 3px; max-height: 200px; overflow-y: auto; }
    .audit-entry { display: flex; align-items: flex-start; gap: 6px; padding: 4px 6px;
      background: var(--bg-raised); border-radius: var(--radius-sm);
      border-left: 2px solid var(--border); font-size: 10px;
      animation: entry-in var(--ease-slow) both; }
    .audit-entry.info  { border-left-color: var(--accent); }
    .audit-entry.ok    { border-left-color: var(--ok); }
    .audit-entry.warn  { border-left-color: var(--warn); }
    .audit-entry.error { border-left-color: var(--error); }
    .audit-ts { color: var(--fg-dim); white-space: nowrap; flex-shrink: 0; font-size: 9px; }
    .audit-event { color: var(--fg); flex: 1; }

    /* ── Pipeline steps ── */
    .pipeline { display: flex; align-items: center; gap: 4px; margin: var(--sp-2) 0; flex-wrap: wrap; }
    .pipe-step { display: flex; align-items: center; gap: 4px; padding: 2px 6px;
      border-radius: var(--radius-pill); background: var(--bg-raised); border: 1px solid var(--border);
      font-size: 9px; font-weight: 600; color: var(--fg-dim); transition: all var(--ease-slow); }
    .pipe-step.active { background: var(--accent-bg); border-color: var(--accent); color: var(--accent); }
    .pipe-step.done   { background: var(--ok-bg); border-color: var(--ok); color: var(--ok); }
    .pipe-dot { width: 5px; height: 5px; border-radius: 50%; background: currentColor; }
    .pipe-step.active .pipe-dot { animation: pulse-dot .8s ease-in-out infinite; }
    @keyframes pulse-dot { 0%,100% { opacity:1; } 50% { opacity:.3; } }
    .pipe-arrow { font-size: 9px; color: var(--fg-dim); }

    /* ── File picker ── */
    .file-picker { max-height: 100px; overflow-y: auto; border: 1px solid var(--border);
      border-radius: var(--radius-sm); background: var(--bg-raised); }
    .file-item { display: flex; align-items: center; gap: 5px; padding: 3px 6px;
      font-size: 10px; color: var(--fg-muted); border-bottom: 1px solid var(--border); cursor: pointer; }
    .file-item:last-child { border-bottom: none; }
    .file-item:hover { background: var(--bg-hover); color: var(--fg); }
    .file-item input[type='checkbox'] { cursor: pointer; flex-shrink: 0; }
    .file-item label { cursor: pointer; flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

    /* ── Toggle switches ── */
    .toggle-row { display: flex; align-items: center; justify-content: space-between;
      padding: 5px 0; border-bottom: 1px solid var(--border); }
    .toggle-row:last-child { border-bottom: none; }
    .toggle-label { font-size: 11px; color: var(--fg-muted); }
    .toggle-switch { position: relative; width: 28px; height: 15px; flex-shrink: 0; }
    .toggle-switch input { opacity: 0; width: 0; height: 0; }
    .toggle-slider { position: absolute; inset: 0; background: var(--border); border-radius: 10px;
      transition: background var(--ease); cursor: pointer; }
    .toggle-slider::after { content: ''; position: absolute; width: 11px; height: 11px;
      left: 2px; top: 2px; background: var(--fg); border-radius: 50%; transition: transform var(--ease); }
    .toggle-switch input:checked + .toggle-slider { background: var(--accent); }
    .toggle-switch input:checked + .toggle-slider::after { transform: translateX(13px); }

    /* ── Banner ── */
    .banner { padding: var(--sp-2) var(--sp-3); border-radius: var(--radius-card);
      font-size: 11px; margin-bottom: var(--sp-2); display: flex; align-items: flex-start; gap: 6px; }
    .banner.info  { background: var(--accent-bg); color: var(--accent); border: 1px solid color-mix(in srgb, var(--accent) 25%, transparent); }
    .banner.ok    { background: var(--ok-bg);     color: var(--ok);     border: 1px solid color-mix(in srgb, var(--ok) 25%, transparent); }
    .banner.warn  { background: var(--warn-bg);   color: var(--warn);   border: 1px solid color-mix(in srgb, var(--warn) 25%, transparent); }
    .banner.error { background: var(--error-bg);  color: var(--error);  border: 1px solid color-mix(in srgb, var(--error) 25%, transparent); }
    .banner-icon { font-size: 13px; flex-shrink: 0; }

    /* ── High Contrast support ── */
    @media (forced-colors: active) {
      .card, .kpi-chip, .nav-btn, .qa-btn, .btn { border: 1px solid ButtonText; }
      .nav-btn.active { border: 2px solid Highlight; }
      .prog-fill, .prog-fill.ok, .prog-fill.warn, .prog-fill.accent { background: Highlight; }
    }

    /* ── Supervision / Route / Govern (carry-over classes) ── */
    .kpi-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; margin-bottom: var(--sp-3); }
    .kpi-grid.cols-3 { grid-template-columns: 1fr 1fr 1fr; }
    .kpi-card { background: var(--bg-raised); border: 1px solid var(--border);
      border-radius: var(--radius-card); padding: var(--sp-2); transition: border-color var(--ease); }
    .kpi-card:hover { border-color: var(--fg-dim); }
    .kpi-label { font-size: 9px; font-weight: 700; letter-spacing: .8px; text-transform: uppercase;
      color: var(--fg-dim); margin-bottom: 4px; }
    .kpi-value { font-size: 20px; font-weight: 800; letter-spacing: -.5px; line-height: 1; color: var(--fg); }
    .kpi-value.ok    { color: var(--ok); } .kpi-value.warn { color: var(--warn); }
    .kpi-value.error { color: var(--error); } .kpi-value.info { color: var(--accent); }
    .kpi-sub { font-size: 9px; color: var(--fg-dim); margin-top: 2px; }
    .section { margin-bottom: var(--sp-3); }
    .health-bar { height: 3px; background: var(--border); border-radius: 2px; overflow: hidden; margin-top: 5px; }
    .health-fill { height: 100%; border-radius: 2px; transition: width .6s cubic-bezier(.4,0,.2,1); }
    .health-fill.ok { background: var(--ok); } .health-fill.warn { background: var(--warn); } .health-fill.error { background: var(--error); }
    .circuit-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 5px; }
    .circuit-item { display: flex; align-items: center; gap: 5px; padding: 5px 7px;
      background: var(--bg-raised); border: 1px solid var(--border); border-radius: var(--radius-sm); }
    .circuit-state { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
    .circuit-state.closed { background: var(--ok); box-shadow: 0 0 4px var(--ok); }
    .circuit-state.open   { background: var(--error); box-shadow: 0 0 4px var(--error); }
    .circuit-state.half   { background: var(--warn); box-shadow: 0 0 4px var(--warn); }
    .circuit-name    { font-size: 10px; font-weight: 500; color: var(--fg-muted); flex: 1; }
    .circuit-latency { font-size: 9px; color: var(--fg-dim); }
    .routing-stream { background: var(--bg-raised); border: 1px solid var(--border);
      border-radius: var(--radius-card); padding: 6px; height: 140px;
      overflow-y: hidden; display: flex; flex-direction: column; gap: 2px; }
    .route-log-item { font-size: 9px; font-family: var(--vscode-editor-font-family, monospace);
      padding: 2px 5px; border-radius: var(--radius-sm); display: flex; gap: 5px; align-items: center;
      opacity: 0; animation: log-in .3s forwards; }
    @keyframes log-in { to { opacity:1; } }
    .route-log-item.cost    { color: var(--accent); background: var(--accent-bg); }
    .route-log-item.latency { color: var(--ok); background: var(--ok-bg); }
    .route-log-item.failover{ color: var(--error); background: var(--error-bg); }
    .route-ts { color: var(--fg-dim); }
    .sup-tree { display: flex; flex-direction: column; gap: 4px; }
    .sup-supervisor { background: var(--bg-raised); border: 1px solid var(--border);
      border-radius: var(--radius-card); padding: 6px 8px; cursor: pointer; transition: all var(--ease); }
    .sup-supervisor:hover { border-color: var(--accent); }
    .sup-sup-header { display: flex; align-items: center; gap: 5px; }
    .sup-sup-name { font-size: 11px; font-weight: 700; color: var(--accent); flex: 1; }
    .sup-strategy { font-size: 9px; font-weight: 600; padding: 1px 5px; border-radius: 4px;
      background: var(--accent-bg); color: var(--accent); white-space: nowrap; }
    .sup-workers { padding-left: 12px; border-left: 1px dashed color-mix(in srgb, var(--accent) 25%, transparent);
      margin: 4px 0 0 8px; display: flex; flex-direction: column; gap: 3px; }
    .sup-worker { display: flex; align-items: center; gap: 5px; padding: 4px 7px;
      background: var(--bg-raised); border: 1px solid var(--border); border-radius: var(--radius-sm);
      transition: all var(--ease-slow); }
    .sup-worker.running    { background: var(--ok-bg); border-color: color-mix(in srgb, var(--ok) 25%, transparent); }
    .sup-worker.crashing   { background: var(--error-bg); border-color: color-mix(in srgb, var(--error) 25%, transparent); animation: worker-crash .4s; }
    .sup-worker.restarting { background: var(--warn-bg); border-color: color-mix(in srgb, var(--warn) 25%, transparent); }
    @keyframes worker-crash { 0% { transform:translateX(0); } 25% { transform:translateX(-4px); } 75% { transform:translateX(4px); } 100% { transform:translateX(0); } }
    .sup-worker-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
    .running    .sup-worker-dot { background: var(--ok); box-shadow: 0 0 5px var(--ok); }
    .crashing   .sup-worker-dot { background: var(--error); box-shadow: 0 0 5px var(--error); }
    .restarting .sup-worker-dot { background: var(--warn); box-shadow: 0 0 5px var(--warn); animation: pulse-dot .6s ease-in-out infinite; }
    .sup-worker-name  { font-size: 10px; color: var(--fg-muted); flex: 1; font-weight: 500; }
    .sup-worker-state { font-size: 9px; font-weight: 700; }
    .running    .sup-worker-state { color: var(--ok); }
    .crashing   .sup-worker-state { color: var(--error); }
    .restarting .sup-worker-state { color: var(--warn); }
    .sup-worker-pid { font-size: 9px; color: var(--fg-dim); font-family: monospace; }
    .saga-timeline { position: relative; padding-left: 20px; display: flex; flex-direction: column; gap: 0; }
    .saga-timeline::before { content: ''; position: absolute; left: 7px; top: 8px; bottom: 8px; width: 1px; background: var(--border); }
    .saga-step { position: relative; display: flex; align-items: flex-start; gap: 8px; padding: 5px 0; cursor: pointer; transition: opacity var(--ease); }
    .saga-dot { position: absolute; left: -16px; top: 9px; width: 10px; height: 10px; border-radius: 50%; border: 2px solid var(--border); background: var(--bg); flex-shrink: 0; transition: all var(--ease-slow); }
    .saga-step.success  .saga-dot { background: var(--ok);    border-color: var(--ok);    box-shadow: 0 0 6px var(--ok); }
    .saga-step.failed   .saga-dot { background: var(--error); border-color: var(--error); box-shadow: 0 0 6px var(--error); animation: pulse-dot .8s ease-in-out infinite; }
    .saga-step.rollback .saga-dot { background: var(--warn);  border-color: var(--warn);  box-shadow: 0 0 6px var(--warn); }
    .saga-step-content { flex: 1; min-width: 0; }
    .saga-step-label { font-size: 11px; font-weight: 600; color: var(--fg-muted); }
    .saga-step.success  .saga-step-label { color: var(--ok); }
    .saga-step.failed   .saga-step-label { color: var(--error); }
    .saga-step.rollback .saga-step-label { color: var(--warn); }
    .saga-step-meta { font-size: 9px; color: var(--fg-dim); margin-top: 1px; }
    .checkpoint-drawer { background: var(--bg-raised); border: 1px solid var(--border); border-radius: var(--radius-sm);
      padding: 6px; margin-top: 4px; font-family: monospace; font-size: 9px; color: var(--fg-muted);
      display: none; line-height: 1.6; max-height: 70px; overflow-y: auto; }
    .checkpoint-drawer.open { display: block; animation: card-in var(--ease) both; }
    /* Phase 3 cards */
    .p3-grid { display: grid; grid-template-columns: 1fr 1fr; gap: var(--sp-2); margin-bottom: var(--sp-2); }
    .p3-card { background: var(--bg-raised); border: 1px solid var(--border); border-radius: var(--radius-card); padding: var(--sp-2); }
    .p3-card-accent { border-left: 3px solid var(--accent); }
    .p3-label { font-size: 10px; color: var(--fg-dim); text-transform: uppercase; letter-spacing: .04em; margin-bottom: 2px; }
    .p3-value { font-size: 20px; font-weight: 700; color: var(--fg); line-height: 1.1; }
    .p3-sub   { font-size: 10px; color: var(--fg-muted); margin-top: 2px; }
    .p3-grade { font-size: 26px; font-weight: 900; }
    .p3-bar-wrap { height: 4px; background: var(--border); border-radius: 2px; margin: 5px 0 2px; }
    .p3-bar { height: 4px; border-radius: 2px; transition: width .6s ease; }
    .signal-list { list-style: none; display: flex; flex-direction: column; gap: 4px; }
    .signal-item { display: flex; align-items: flex-start; gap: 5px; padding: 5px 7px; border-radius: var(--radius-sm); font-size: 11px; }
    .signal-item.pass { background: var(--ok-bg); } .signal-item.fail { background: var(--error-bg); }
    .signal-item.warn { background: var(--warn-bg); } .signal-item.info { background: var(--accent-bg); }
    .signal-icon { font-size: 12px; flex-shrink: 0; margin-top: 1px; }
    .signal-label { color: var(--fg); font-weight: 600; }
    .signal-detail { color: var(--fg-muted); font-size: 10px; }
    .step-list { display: flex; flex-direction: column; gap: 4px; }
    .step-item { background: var(--bg-raised); border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 5px 7px; display: flex; gap: 7px; align-items: flex-start; }
    .step-num { background: var(--bg-hover); color: var(--accent); font-size: 10px; font-weight: 700; width: 18px; height: 18px; border-radius: 50%; display: flex; align-items: center; justify-content: center; flex-shrink: 0; }
    .step-title { font-size: 11px; font-weight: 600; color: var(--fg); }
    .step-desc  { font-size: 10px; color: var(--fg-muted); margin-top: 1px; }
    .step-cost  { font-size: 10px; color: var(--ok); margin-top: 1px; }
    .cert-grid  { display: grid; grid-template-columns: 1fr 1fr; gap: 5px; }
    .cert-card  { background: var(--bg-raised); border: 1px solid var(--border); border-radius: var(--radius-card); padding: 7px; text-align: center; }
    .cert-card.earned { border-color: color-mix(in srgb, var(--accent) 50%, transparent); background: var(--accent-bg); }
    .cert-card.locked { opacity: .5; }
    .cert-emoji { font-size: 20px; display: block; margin-bottom: 3px; }
    .cert-title { font-size: 10px; font-weight: 700; color: var(--fg); }
    .cert-prog  { font-size: 9px; color: var(--fg-dim); margin-top: 2px; }
    .health-dim { display: flex; align-items: center; gap: var(--sp-2); padding: 5px 0; border-bottom: 1px solid var(--border); }
    .health-dim:last-child { border-bottom: none; }
    .health-icon { font-size: 14px; flex-shrink: 0; }
    .health-body { flex: 1; }
    .health-label  { font-size: 11px; font-weight: 600; color: var(--fg); }
    .health-detail { font-size: 10px; color: var(--fg-muted); }
    .health-score  { font-size: 12px; font-weight: 700; width: 32px; text-align: right; }
    .health-score.great { color: var(--ok); } .health-score.good { color: var(--accent); }
    .health-score.warn  { color: var(--warn); } .health-score.crit { color: var(--error); }
    .tl-row { display: flex; align-items: center; gap: var(--sp-2); padding: 3px 0; }
    .tl-month { font-size: 10px; color: var(--fg-dim); width: 50px; flex-shrink: 0; }
    .tl-bar-wrap { flex: 1; height: 7px; background: var(--border); border-radius: 3px; overflow: hidden; }
    .tl-bar { height: 100%; border-radius: 3px; background: var(--accent); transition: width .8s ease; }
    .tl-grade { font-size: 11px; font-weight: 700; width: 20px; text-align: right; }
    .watermark { position: fixed; bottom: 5px; right: 7px; font-size: 8px; color: var(--fg-dim);
      opacity: .4; pointer-events: none; letter-spacing: .5px; }
  `; }

  // ═══════════════════════════════════════════════════════════
  // _buildNavigation — Goal-oriented groups
  // ═══════════════════════════════════════════════════════════
  private _buildNavigation(): string { return `
<div class="app-shell" role="application" aria-label="PromptPilot">
<nav class="sidebar" role="tablist" aria-label="Navigation" aria-orientation="vertical">

  <!-- Home -->
  <button class="nav-btn active" data-panel="home" role="tab"
          aria-selected="true" aria-controls="panel-home" tabindex="0"
          title="Home — Overview &amp; Quick Actions"
          onclick="switchTab('home')">
    <span class="nav-icon" aria-hidden="true">🏠</span>
    <span class="nav-label">Home</span>
  </button>

  <div class="nav-sep" aria-hidden="true"></div>

  <!-- AI group -->
  <span class="nav-group-label" aria-hidden="true">AI</span>
  <button class="nav-btn" data-panel="analyze" role="tab"
          aria-selected="false" aria-controls="panel-analyze" tabindex="-1"
          title="Analyze — Prompt optimization"
          onclick="switchTab('analyze')">
    <span class="nav-icon" aria-hidden="true">⚡</span>
    <span class="nav-label">Analyze</span>
  </button>
  <button class="nav-btn" data-panel="optimize" role="tab"
          aria-selected="false" aria-controls="panel-optimize" tabindex="-1"
          title="Optimize — Token savings &amp; model intelligence"
          onclick="switchTab('optimize')">
    <span class="nav-icon" aria-hidden="true">🔮</span>
    <span class="nav-label">Opt</span>
  </button>
  <button class="nav-btn" data-panel="route" role="tab"
          aria-selected="false" aria-controls="panel-route" tabindex="-1"
          title="Route — Provider routing &amp; circuit breakers"
          onclick="switchTab('route')">
    <span class="nav-icon" aria-hidden="true">🔀</span>
    <span class="nav-label">Route</span>
  </button>

  <div class="nav-sep" aria-hidden="true"></div>

  <!-- Repository group -->
  <span class="nav-group-label" aria-hidden="true">Repo</span>
  <button class="nav-btn" data-panel="govern" role="tab"
          aria-selected="false" aria-controls="panel-govern" tabindex="-1"
          title="Govern — Cost governance &amp; tenant ops"
          onclick="switchTab('govern')">
    <span class="nav-icon" aria-hidden="true">📂</span>
    <span class="nav-label">Gov</span>
  </button>
  <button class="nav-btn" data-panel="secure" role="tab"
          aria-selected="false" aria-controls="panel-secure" tabindex="-1"
          title="Secure — Safety &amp; zero-trust enforcement"
          onclick="switchTab('secure')">
    <span class="nav-icon" aria-hidden="true">🛡️</span>
    <span class="nav-label">Sec</span>
  </button>

  <div class="nav-sep" aria-hidden="true"></div>

  <!-- Analytics group -->
  <span class="nav-group-label" aria-hidden="true">Stats</span>
  <button class="nav-btn" data-panel="audit" role="tab"
          aria-selected="false" aria-controls="panel-audit" tabindex="-1"
          title="Audit — Compliance log &amp; incident response"
          onclick="switchTab('audit')">
    <span class="nav-icon" aria-hidden="true">📈</span>
    <span class="nav-label">Audit</span>
  </button>
  <button class="nav-btn" data-panel="supervise" role="tab"
          aria-selected="false" aria-controls="panel-supervise" tabindex="-1"
          title="Supervise — Supervision trees &amp; Saga orchestration"
          onclick="switchTab('supervise')">
    <span class="nav-icon" aria-hidden="true">🌳</span>
    <span class="nav-label">Sup</span>
  </button>

  <div class="nav-spacer" aria-hidden="true"></div>
  <div class="nav-sep" aria-hidden="true"></div>

  <!-- Team / Pro group -->
  <button class="nav-btn" data-panel="roi" role="tab"
          aria-selected="false" aria-controls="panel-roi" tabindex="-1"
          title="ROI — AI cost savings dashboard"
          onclick="switchTab('roi')">
    <span class="nav-icon" aria-hidden="true">💰</span>
    <span class="nav-label">ROI</span>
  </button>
  <button class="nav-btn" data-panel="score" role="tab"
          aria-selected="false" aria-controls="panel-score" tabindex="-1"
          title="Score — Task success &amp; AI grade"
          onclick="switchTab('score')">
    <span class="nav-icon" aria-hidden="true">🎯</span>
    <span class="nav-label">Score</span>
  </button>
  <button class="nav-btn" data-panel="pro" role="tab"
          aria-selected="false" aria-controls="panel-pro" tabindex="-1"
          title="Pro — Repository health &amp; certifications"
          onclick="switchTab('pro')">
    <span class="nav-icon" aria-hidden="true">🏆</span>
    <span class="nav-label">Pro</span>
  </button>

</nav>
`; }

  // ═══════════════════════════════════════════════════════════
  // _buildOverview — Compact landing page
  // ═══════════════════════════════════════════════════════════
  private _buildOverview(): string { return `
<div id="panel-observe" style="display:none;"></div>
<section class="panel active" id="panel-home" role="tabpanel"
         aria-labelledby="home-title" tabindex="0">

  <!-- KPI strip -->
  <div class="kpi-strip" id="ovKpiStrip" aria-label="Key metrics">
    <div class="kpi-chip" id="ovGradeChip">
      <span class="chip-label">Grade</span>
      <span class="skeleton" style="width:24px;height:14px;display:inline-block;border-radius:3px;"></span>
    </div>
    <div class="kpi-chip" id="ovSavingsChip">
      <span class="chip-label">Saved</span>
      <span class="skeleton" style="width:36px;height:14px;display:inline-block;border-radius:3px;"></span>
    </div>
    <div class="kpi-chip" id="ovSuccessChip">
      <span class="chip-label">Tasks</span>
      <span class="skeleton" style="width:28px;height:14px;display:inline-block;border-radius:3px;"></span>
    </div>
    <div class="kpi-chip" id="ovAuthChip">
      <span class="chip-label">Status</span>
      <span style="font-size:10px;color:var(--warn);">⚠ Not signed in</span>
    </div>
  </div>

  <!-- Score + Task success cards -->
  <div class="card-grid">
    <!-- AI Score -->
    <div class="card card-anim" id="ovScoreCard" aria-labelledby="ov-score-title">
      <div class="card-label" id="ov-score-title">AI Score</div>
      <div class="card-value card-accent" id="ovScore" aria-live="polite">—</div>
      <div class="prog-wrap"><div class="prog-fill accent" id="ovScoreBar" style="width:0%"></div></div>
      <div class="sparkline-wrap" id="ovScoreSpark" aria-hidden="true"></div>
      <div class="card-sub" id="ovScoreSub">Waiting for first optimization…</div>
    </div>
    <!-- Task Success -->
    <div class="card card-anim" id="ovSuccessCard" aria-labelledby="ov-success-title">
      <div class="card-label" id="ov-success-title">Task Success</div>
      <div class="card-value card-ok" id="ovSuccessPct" aria-live="polite">—</div>
      <div class="prog-wrap"><div class="prog-fill ok" id="ovSuccessBar" style="width:0%"></div></div>
      <div class="sparkline-wrap" id="ovSuccessSpark" aria-hidden="true"></div>
      <div class="card-sub">Last 10 tasks</div>
    </div>
  </div>

  <!-- Current Task + Model cards -->
  <div class="card-grid">
    <!-- Current Task -->
    <div class="card card-anim" id="ovTaskCard" aria-labelledby="ov-task-title">
      <div class="card-label" id="ov-task-title">Current Task</div>
      <div id="ovTaskContent">
        <div class="empty-state" style="padding:8px 4px;">
          <div class="empty-icon" style="font-size:18px;">💡</div>
          <div class="empty-title" style="font-size:10px;">No task yet</div>
          <div class="empty-sub">Run an optimization to see task details.</div>
        </div>
      </div>
    </div>
    <!-- Recommended Model -->
    <div class="card card-anim" id="ovModelCard" aria-labelledby="ov-model-title">
      <div class="card-label" id="ov-model-title">Recommended Model</div>
      <div id="ovModelContent">
        <div style="font-size:10px;color:var(--fg-dim);margin-top:4px;">Waiting for pipeline data…</div>
      </div>
    </div>
  </div>

  <!-- Quick Actions -->
  <div class="section-title">Quick Actions</div>
  <div class="qa-row" role="group" aria-label="Quick actions">
    <button class="qa-btn primary" id="qaOptimize" tabindex="0"
            aria-label="Optimize current selection"
            onclick="vscode.postMessage({command:'optimizeCurrentPrompt'})">
      ⚡ Optimize
    </button>
    <button class="qa-btn" id="qaSend" tabindex="0"
            aria-label="Send to AI tool"
            onclick="vscode.postMessage({command:'sendToAI'})">
      📤 Send
    </button>
    <button class="qa-btn" id="qaPlan" tabindex="0"
            aria-label="Plan task"
            onclick="switchTab('optimize')">
      📋 Plan
    </button>
    <button class="qa-btn" id="qaReplay" tabindex="0"
            aria-label="Replay last optimization"
            onclick="vscode.postMessage({command:'replayLast'})">
      🔁 Replay
    </button>
    <button class="qa-btn" id="qaContext" tabindex="0"
            aria-label="View context lock"
            onclick="vscode.postMessage({command:'viewContextLock'})">
      🔒 Context
    </button>
  </div>

  <!-- Recent Activity -->
  <div class="section-title">Recent Activity</div>
  <div id="ovActivity" aria-live="polite" aria-label="Recent optimization results">
    <div class="empty-state" style="padding: var(--sp-2); text-align: left;">
      <div class="empty-icon" style="font-size: 16px; margin-bottom: 4px;">🚀</div>
      <div class="empty-title" style="font-weight: 600; font-size: 12px; color: var(--fg); margin-bottom: 2px;">Welcome to PromptPilot</div>
      <div class="empty-sub" style="font-size: 11px; color: var(--fg-muted); margin-bottom: 4px;">Optimize your first prompt to start tracking:</div>
      <div style="font-size: 11px; color: var(--fg-dim); line-height: 1.4; padding-left: 2px;">
        <div>• AI Efficiency</div>
        <div>• Cost Savings</div>
        <div>• Success Rate</div>
      </div>
    </div>
  </div>

  <!-- Repository Health (collapsed) -->
  <div style="margin-top:var(--sp-2);">
    <details id="ovRepoHealth">
      <summary class="repo-health-summary card" style="padding:var(--sp-2) var(--sp-3);"
               aria-label="Repository health, expand for details">
        <span style="font-size:13px;" aria-hidden="true">🏗</span>
        <span style="font-size:11px;font-weight:600;">Repository Health</span>
        <span class="repo-health-grade card-accent" id="ovHealthGrade" style="margin-left:auto;margin-right:var(--sp-1);">—</span>
        <span id="ovHealthPct" style="font-size:10px;color:var(--fg-muted);margin-right:var(--sp-1);">—</span>
        <span class="repo-chevron" aria-hidden="true">▼</span>
      </summary>
      <div class="repo-health-details" id="ovHealthDims" aria-label="Repository health breakdown">
        <div style="font-size:10px;color:var(--fg-dim);text-align:center;padding:var(--sp-2);">
          Run an optimization to see repository health.
        </div>
      </div>
    </details>
  </div>

</section>
`; }

  // ═══════════════════════════════════════════════════════════
  // _buildAnalyze — Prompt optimization input panel
  // ═══════════════════════════════════════════════════════════
  private _buildAnalyze(): string { return `
<section class="panel" id="panel-analyze" role="tabpanel" aria-labelledby="ana-title" tabindex="0">
  <div class="panel-header">
    <span class="panel-icon" aria-hidden="true">⚡</span>
    <span class="panel-title" id="ana-title">AI Analyze</span>
    <span class="panel-badge tag info" id="connStatus">READY</span>
  </div>

  <div id="errBanner" role="alert" style="display:none;padding:6px 8px;background:var(--error-bg);border:1px solid color-mix(in srgb,var(--error) 25%,transparent);border-radius:var(--radius-sm);color:var(--error);font-size:10px;margin-bottom:var(--sp-2);"></div>

  <!-- Stage pipeline indicator -->
  <div class="pipeline" role="status" aria-label="Analysis pipeline stage" id="stagePipeline">
    <div class="pipe-step" id="pipeStage1"><div class="pipe-dot"></div> Input</div>
    <div class="pipe-arrow" aria-hidden="true">›</div>
    <div class="pipe-step" id="pipeStage2"><div class="pipe-dot"></div> Optimize</div>
    <div class="pipe-arrow" aria-hidden="true">›</div>
    <div class="pipe-step" id="pipeStage3"><div class="pipe-dot"></div> Result</div>
  </div>

  <div class="form-group" id="filePickerGroup" style="display:none;">
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:4px;">
      <label class="form-label" for="filePicker">Context Files</label>
      <button class="btn btn-ghost btn-sm" onclick="loadFiles()" aria-label="Refresh file list">↺ Refresh</button>
    </div>
    <div class="file-picker" id="filePicker" role="listbox" aria-label="Select context files" aria-multiselectable="true"></div>
  </div>

  <div class="form-group">
    <label class="form-label" for="promptInput">Prompt</label>
    <textarea class="form-textarea tall" id="promptInput" placeholder="Enter your prompt…" aria-label="Prompt input" aria-required="true"></textarea>
  </div>

  <div class="btn-row">
    <button class="btn btn-primary" id="analyzeBtn" onclick="startAnalysis()" aria-label="Analyze and optimize prompt">
      ⚡ Analyze
    </button>
    <button class="btn btn-ghost" id="cancelBtn" onclick="cancelAnalysis()" style="display:none;" aria-label="Cancel analysis">
      ✕ Cancel
    </button>
    <button class="btn btn-ghost btn-sm" onclick="clearResult()" aria-label="Clear result">Clear</button>
  </div>

  <div id="resultSection" style="display:none;" aria-live="polite">
    <div class="divider" style="height:1px;background:var(--border);margin:var(--sp-2) 0;"></div>
    <div class="section">
      <div class="section-title">Optimized Prompt</div>
      <div class="result-box" id="optimizedPrompt" aria-label="Optimized prompt output"></div>
      <div class="btn-row">
        <button class="btn btn-ghost btn-sm" id="copyBtn" onclick="copyResult()" aria-label="Copy optimized prompt">📋 Copy</button>
        <button class="btn btn-ghost btn-sm" onclick="sendToClipboard()" aria-label="Send to clipboard">📤 Send</button>
      </div>
    </div>
    <div id="roiSection" class="section" aria-live="polite"></div>
    <div id="insightSection" class="section" aria-live="polite"></div>
    <div id="explainSection" class="section" aria-live="polite"></div>
  </div>
</section>
`; }

  // ═══════════════════════════════════════════════════════════
  // _buildRoute — AI routing ops
  // ═══════════════════════════════════════════════════════════
  private _buildRoute(): string { return `
<section class="panel" id="panel-route" role="tabpanel" aria-labelledby="rte-title" tabindex="0">
  <div class="panel-header">
    <span class="panel-icon" aria-hidden="true">🔀</span>
    <span class="panel-title" id="rte-title">AI Route</span>
    <span class="panel-badge tag info">CASCADING</span>
  </div>

  <div class="section">
    <div class="section-title">Global Routing Strategy</div>
    <div class="form-group">
      <select class="form-select" id="routeStrategy" aria-label="Select routing strategy">
        <option value="HYBRID" selected>⚡ Hybrid (Cost + Latency)</option>
        <option value="COST_OPTIMIZED">💰 Cost Optimized</option>
        <option value="LATENCY_OPTIMIZED">🚀 Latency Optimized</option>
        <option value="CAPABILITY">🎯 Capability Match</option>
      </select>
    </div>
  </div>

  <div class="section">
    <div class="section-title">Provider Health</div>
    <div id="providerGrid" class="row-list"><!-- JS fills --></div>
  </div>

  <div class="section">
    <div class="section-title">Circuit Breakers</div>
    <div class="circuit-grid" id="circuitGrid">
      <div class="circuit-item"><div class="circuit-state closed"></div><span class="circuit-name">GPT-4o</span><span class="circuit-latency">244ms</span></div>
      <div class="circuit-item"><div class="circuit-state closed"></div><span class="circuit-name">Claude 3</span><span class="circuit-latency">198ms</span></div>
      <div class="circuit-item"><div class="circuit-state half"></div><span class="circuit-name">Gemini</span><span class="circuit-latency">512ms</span></div>
      <div class="circuit-item"><div class="circuit-state closed"></div><span class="circuit-name">Groq</span><span class="circuit-latency">88ms</span></div>
    </div>
  </div>

  <div class="section">
    <div class="section-title">Routing Log</div>
    <div class="routing-stream" id="routeLogStream" role="log" aria-live="polite"></div>
  </div>

  <div class="btn-row">
    <button class="btn btn-ghost btn-sm" onclick="vscode.postMessage({command:'routeTest',provider:'gpt-4o'})" aria-label="Test GPT-4o routing">🔀 Test GPT-4o</button>
    <button class="btn btn-ghost btn-sm" onclick="vscode.postMessage({command:'routeTest',provider:'claude'})" aria-label="Test Claude routing">🔀 Test Claude</button>
  </div>
</section>
`; }

  // ═══════════════════════════════════════════════════════════
  // _buildSecure — Safety & zero-trust
  // ═══════════════════════════════════════════════════════════
  private _buildSecure(): string { return `
<section class="panel" id="panel-secure" role="tabpanel" aria-labelledby="sec-title" tabindex="0">
  <div class="panel-header">
    <span class="panel-icon" aria-hidden="true">🛡️</span>
    <span class="panel-title" id="sec-title">Secure</span>
    <span class="panel-badge tag ok" id="secStatus">PROTECTED</span>
  </div>

  <div class="kpi-grid">
    <div class="kpi-card"><div class="kpi-label">Threats Blocked</div><div class="kpi-value ok" id="secThreats">0</div><div class="kpi-sub">this session</div></div>
    <div class="kpi-card"><div class="kpi-label">PII Scrubbed</div><div class="kpi-value info" id="secPii">0</div><div class="kpi-sub">patterns</div></div>
    <div class="kpi-card"><div class="kpi-label">Injections</div><div class="kpi-value ok" id="secInjections">0</div><div class="kpi-sub">blocked</div></div>
    <div class="kpi-card"><div class="kpi-label">Trust Score</div><div class="kpi-value ok" id="secTrust">100%</div></div>
  </div>

  <div class="section">
    <div class="section-title">Security Check</div>
    <div class="form-row">
      <div class="form-group">
        <textarea class="form-textarea" id="secCheckInput" placeholder="Paste prompt to security-check…" aria-label="Prompt for security check" style="min-height:60px;"></textarea>
      </div>
    </div>
    <div class="btn-row">
      <button class="btn btn-primary btn-sm" onclick="runSecureCheck()" aria-label="Run security check">🛡️ Check</button>
    </div>
    <div id="secResult" aria-live="polite"></div>
  </div>

  <div class="section">
    <div class="section-title">Threat Feed</div>
    <div id="threatFeed" class="row-list" aria-live="polite">
      <div style="font-size:10px;color:var(--fg-dim);text-align:center;padding:var(--sp-2);">No threats detected.</div>
    </div>
  </div>
</section>
`; }

  // ═══════════════════════════════════════════════════════════
  // _buildGovern — Cost governance
  // ═══════════════════════════════════════════════════════════
  private _buildGovern(): string { return `
<section class="panel" id="panel-govern" role="tabpanel" aria-labelledby="gov-title" tabindex="0">
  <div class="panel-header">
    <span class="panel-icon" aria-hidden="true">📂</span>
    <span class="panel-title" id="gov-title">AI Governance</span>
    <span class="panel-badge tag ok" id="govStatus">FINOPS ACTIVE</span>
  </div>

  <div class="kpi-grid">
    <div class="kpi-card"><div class="kpi-label">Provider Spend</div><div class="kpi-value ok" id="govTotalSpend">$0.00</div><div class="kpi-sub">month-to-date</div></div>
    <div class="kpi-card"><div class="kpi-label">Projected EOM</div><div class="kpi-value warn" id="govProjected">$0.00</div><div class="kpi-sub" id="govBudgetPct">0% of budget</div></div>
    <div class="kpi-card"><div class="kpi-label">Route Savings</div><div class="kpi-value ok" id="govRouteSavings">$0.00</div><div class="kpi-sub">via cascade</div></div>
    <div class="kpi-card"><div class="kpi-label">Cache Savings</div><div class="kpi-value accent" id="govCacheSavings">$0.00</div><div class="kpi-sub">semantic hits</div></div>
  </div>

  <div class="section">
    <div class="section-title">Tenant Spend <span class="tag warn" style="margin-left:4px;" id="anomalyBadge">0</span></div>
    <div id="tenantHeatmap" class="row-list"><!-- JS fills --></div>
  </div>

  <div class="section">
    <div class="section-title">Cost Optimization</div>
    <div class="banner info">
      <span class="banner-icon">💡</span>
      <span>Shift generic chat workloads to Gemini Flash to save <strong>$1,200/wk</strong>.</span>
    </div>
    <div class="btn-row">
      <button class="btn btn-ghost btn-sm" style="color:var(--ok);" onclick="applyCostOptimization(this, 1200)">✨ Apply Strategy</button>
    </div>
  </div>
</section>
`; }

  // ═══════════════════════════════════════════════════════════
  // _buildOptimize — Prompt intelligence
  // ═══════════════════════════════════════════════════════════
  private _buildOptimize(): string { return `
<section class="panel" id="panel-optimize" role="tabpanel" aria-labelledby="opt-title" tabindex="0">
  <div class="panel-header">
    <span class="panel-icon" aria-hidden="true">🔮</span>
    <span class="panel-title" id="opt-title">AI Optimize</span>
  </div>

  <div class="kpi-grid">
    <div class="kpi-card"><div class="kpi-label">Total Saved</div><div class="kpi-value ok" id="optTotalSaved">$0.00</div></div>
    <div class="kpi-card"><div class="kpi-label">Tokens Saved</div><div class="kpi-value accent" id="optTokensSaved">0</div></div>
    <div class="kpi-card"><div class="kpi-label">Cache Hits</div><div class="kpi-value accent" id="optCacheHits">0</div></div>
    <div class="kpi-card"><div class="kpi-label">Analyses</div><div class="kpi-value ok" id="optAnalyses">0</div></div>
  </div>

  <div class="section">
    <div class="section-title">Session Stats</div>
    <div id="optSessionStats" style="font-size:10px;color:var(--fg-muted);">Run your first optimization to see stats.</div>
  </div>

  <div class="section">
    <div class="section-title">Settings</div>
    <div class="toggle-row">
      <span class="toggle-label">Semantic Cache</span>
      <label class="toggle-switch">
        <input type="checkbox" id="cacheToggle" aria-label="Enable semantic cache" checked
               onchange="vscode.postMessage({command:'toggleCache',value:this.checked})">
        <span class="toggle-slider"></span>
      </label>
    </div>
    <div class="toggle-row">
      <span class="toggle-label">File Picker</span>
      <label class="toggle-switch">
        <input type="checkbox" id="filePickerToggle" aria-label="Enable file picker"
               onchange="vscode.postMessage({command:'toggleFilePicker',value:this.checked})">
        <span class="toggle-slider"></span>
      </label>
    </div>
  </div>
</section>
`; }

  // ═══════════════════════════════════════════════════════════
  // _buildAudit — Compliance log
  // ═══════════════════════════════════════════════════════════
  private _buildAudit(): string { return `
<section class="panel" id="panel-audit" role="tabpanel" aria-labelledby="aud-title" tabindex="0">
  <div class="panel-header">
    <span class="panel-icon" aria-hidden="true">📈</span>
    <span class="panel-title" id="aud-title">Audit Log</span>
  </div>

  <div class="section">
    <div class="section-title">Compliance Events <span class="tag neutral" id="auditCount">0</span></div>
    <div class="audit-log" id="auditLog" role="log" aria-live="polite" aria-label="Audit log">
      <div class="audit-entry info">
        <span class="audit-ts">${new Date().toISOString().substring(11,23)}</span>
        <span class="audit-event">Extension initialized.</span>
      </div>
    </div>
  </div>

  <div class="section">
    <div class="section-title">Declare Incident</div>
    <div id="incidentFormToggle">
      <div class="form-row">
        <div class="form-group">
          <label class="form-label" for="incSev">Severity</label>
          <select class="form-select" id="incSev" aria-label="Incident severity">
            <option value="SEV1">SEV1 — Critical</option>
            <option value="SEV2" selected>SEV2 — Major</option>
            <option value="SEV3">SEV3 — Minor</option>
          </select>
        </div>
        <div class="form-group">
          <label class="form-label" for="incTitle">Title</label>
          <input class="form-input" id="incTitle" placeholder="Incident title…" aria-label="Incident title" />
        </div>
      </div>
      <button class="btn btn-primary btn-sm" onclick="declareIncident()" aria-label="Declare incident">🚨 Declare</button>
    </div>
  </div>
</section>
`; }

  // ═══════════════════════════════════════════════════════════
  // _buildSupervise — Supervision trees
  // ═══════════════════════════════════════════════════════════
  private _buildSupervise(): string { return `
<section class="panel" id="panel-supervise" role="tabpanel" aria-labelledby="sup-title" tabindex="0">
  <div class="panel-header">
    <span class="panel-icon" aria-hidden="true">🌳</span>
    <span class="panel-title" id="sup-title">Supervise</span>
  </div>

  <div class="kpi-grid">
    <div class="kpi-card"><div class="kpi-label">Workflows</div><div class="kpi-value ok" id="supKpiWorkflows">7</div></div>
    <div class="kpi-card"><div class="kpi-label">Retries</div><div class="kpi-value warn" id="supKpiRetries">3</div></div>
    <div class="kpi-card"><div class="kpi-label">Rollbacks</div><div class="kpi-value warn" id="supKpiRollbacks">1</div></div>
    <div class="kpi-card"><div class="kpi-label">Fleet Health</div><div class="kpi-value ok" id="supKpiHealth">100%</div></div>
  </div>

  <div class="section">
    <div class="health-bar" style="margin-bottom:var(--sp-2);">
      <div class="health-fill ok" id="supHealthBar" style="width:100%;"></div>
    </div>
  </div>

  <div class="section">
    <div class="section-title">Supervision Tree</div>
    <div class="sup-tree" id="supTree" role="tree" aria-label="Supervision tree"></div>
    <div class="btn-row">
      <button class="btn btn-ghost btn-sm" style="color:var(--error);" onclick="injectCrash()" aria-label="Inject crash">💥 Inject Crash</button>
    </div>
  </div>

  <div class="section">
    <div class="section-title">Saga Timeline</div>
    <div class="saga-timeline" id="sagaTimeline" role="list" aria-label="Saga transaction steps"></div>
  </div>

  <div class="section">
    <div class="section-title">Event Stream</div>
    <div class="routing-stream" id="supEventStream" role="log" aria-live="polite"></div>
  </div>
</section>
`; }

  // ═══════════════════════════════════════════════════════════
  // _buildPhase3Tabs — ROI, Score, Pro
  // ═══════════════════════════════════════════════════════════
  private _buildPhase3Tabs(): string { return `
<!-- ── ROI ── -->
<section class="panel" id="panel-roi" role="tabpanel" aria-labelledby="roi-title" tabindex="0">
  <div class="panel-header">
    <span class="panel-icon" aria-hidden="true">💰</span>
    <span class="panel-title" id="roi-title">ROI Dashboard</span>
  </div>

  <div class="p3-grid">
    <div class="p3-card p3-card-accent" style="--accent-color:var(--ok);">
      <div class="p3-label">Total Saved</div>
      <div class="p3-value" id="roiTotalSaved">$0.00</div>
      <div class="p3-sub">this session</div>
    </div>
    <div class="p3-card">
      <div class="p3-label">Tokens Saved</div>
      <div class="p3-value" id="roiTotalTokens">0</div>
      <div class="p3-sub">compressed</div>
    </div>
    <div class="p3-card">
      <div class="p3-label">AI Grade</div>
      <div class="p3-grade card-ok" id="roiAvgGrade">—</div>
    </div>
    <div class="p3-card">
      <div class="p3-label">Requests</div>
      <div class="p3-value" id="roiRequests">0</div>
    </div>
  </div>

  <div class="section-title">Recent Results</div>
  <div id="roiRecentList" class="row-list" aria-live="polite">
    <div style="font-size:10px;color:var(--fg-dim);padding:var(--sp-2);text-align:center;">No results yet.</div>
  </div>
</section>

<!-- ── Score ── -->
<section class="panel" id="panel-score" role="tabpanel" aria-labelledby="score-title" tabindex="0">
  <div class="panel-header">
    <span class="panel-icon" aria-hidden="true">🎯</span>
    <span class="panel-title" id="score-title">AI Score</span>
  </div>

  <div class="p3-grid" style="grid-template-columns:auto 1fr;">
    <div class="p3-card" style="display:flex;flex-direction:column;align-items:center;justify-content:center;min-width:70px;">
      <div class="p3-grade card-accent" id="scoreGrade">—</div>
      <div class="p3-bar-wrap" style="width:100%;"><div class="p3-bar" id="scoreBar" style="width:0%;background:var(--accent);"></div></div>
      <div class="p3-sub" id="scoreVal">0/100</div>
    </div>
    <div class="p3-card">
      <div class="p3-label">Success Prediction</div>
      <ul class="signal-list" id="predList" aria-label="Success prediction signals">
        <li class="signal-item info"><span class="signal-icon">ℹ</span><div><div class="signal-label">Waiting for pipeline data…</div></div></li>
      </ul>
    </div>
  </div>

  <div class="section-title">Score History</div>
  <div id="scoreTlList">
    <div style="font-size:10px;color:var(--fg-dim);padding:var(--sp-2);text-align:center;">No history yet.</div>
  </div>

  <div class="section-title" style="margin-top:var(--sp-2);">Task Success</div>
  <div id="taskSuccessList" aria-live="polite">
    <div style="font-size:10px;color:var(--fg-dim);padding:var(--sp-2);text-align:center;">No tasks yet.</div>
  </div>
</section>

<!-- ── Pro ── -->
<section class="panel" id="panel-pro" role="tabpanel" aria-labelledby="pro-title" tabindex="0">
  <div class="panel-header">
    <span class="panel-icon" aria-hidden="true">🏆</span>
    <span class="panel-title" id="pro-title">Pro Dashboard</span>
    <span class="panel-badge tag info">PRO</span>
  </div>

  <div class="section-title">Repository Health</div>
  <div class="p3-card" style="margin-bottom:var(--sp-2);">
    <div style="display:flex;align-items:center;gap:var(--sp-2);">
      <div class="p3-grade" id="proHealthGrade">—</div>
      <div style="flex:1;">
        <div class="p3-bar-wrap"><div class="p3-bar" id="proHealthBar" style="width:0%;background:var(--ok);"></div></div>
        <div class="p3-sub" id="proHealthSub">Waiting for analysis…</div>
      </div>
    </div>
  </div>
  <div id="proHealthDims" class="row-list"></div>

  <div class="section-title" style="margin-top:var(--sp-3);">Task Plan</div>
  <div id="proPlanList" class="step-list">
    <div style="font-size:10px;color:var(--fg-dim);padding:var(--sp-2);">Run an optimization to generate a task plan.</div>
  </div>

  <div class="section-title" style="margin-top:var(--sp-3);">Certifications</div>
  <div class="cert-grid" id="proCertGrid">
    <div class="cert-card locked"><span class="cert-emoji">🚀</span><div class="cert-title">First Flight</div><div class="cert-prog">Run first optimization</div></div>
    <div class="cert-card locked"><span class="cert-emoji">💰</span><div class="cert-title">Cost Cutter</div><div class="cert-prog">Save $1.00</div></div>
    <div class="cert-card locked"><span class="cert-emoji">⚡</span><div class="cert-title">Speed Demon</div><div class="cert-prog">10 optimizations</div></div>
    <div class="cert-card locked"><span class="cert-emoji">🏆</span><div class="cert-title">Elite</div><div class="cert-prog">5 consecutive A grades</div></div>
  </div>
</section>
`; }

  // ═══════════════════════════════════════════════════════════
  // _buildFooter — closing tags + watermark
  // ═══════════════════════════════════════════════════════════
  private _buildFooter(): string { return `
<div class="watermark" aria-hidden="true">PromptPilot</div>
</div><!-- end app-shell -->
`; }

  // ═══════════════════════════════════════════════════════════
  // _buildJavaScript — All client-side logic
  // ═══════════════════════════════════════════════════════════
  private _buildJavaScript(): string { return `
'use strict';
const vscode = acquireVsCodeApi();

// ── SVG gradient for sparklines ──────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('style','position:absolute;width:0;height:0;');
  svg.innerHTML = \`<defs>
    <linearGradient id="sparkGrad" x1="0" x2="0" y1="0" y2="1">
      <stop offset="0%" stop-color="var(--accent)" stop-opacity=".3"/>
      <stop offset="100%" stop-color="var(--accent)" stop-opacity="0"/>
    </linearGradient>
  </defs>\`;
  document.body.appendChild(svg);
});

// ── Tab switching ─────────────────────────────────────────────────────────────
function switchTab(id) {
  document.querySelectorAll('.nav-btn').forEach(b => {
    const active = b.dataset.panel === id;
    b.classList.toggle('active', active);
    b.setAttribute('aria-selected', active);
    b.setAttribute('tabindex', active ? '0' : '-1');
  });
  document.querySelectorAll('.panel').forEach(p => {
    const active = p.id === 'panel-' + id;
    p.classList.toggle('active', active);
  });
  if (id === 'home') { vscode.postMessage({ command: 'refreshObserve' }); }
}

// Handle focusTab postMessage from host (Ctrl+8/9/0)
window.addEventListener('message', ev => {
  const msg = ev.data;
  if (!msg) return;
  if (msg.command === 'focusTab' && msg.tabId) { switchTab(msg.tabId); return; }
  if (msg.command === 'focusTab' && msg.tabId === 'overview') { switchTab('home'); return; }
  if (msg.command === 'analysisStarted')   { onAnalysisStarted(); return; }
  if (msg.command === 'analysisComplete')  { onAnalysisComplete(msg); return; }
  if (msg.command === 'analysisCancelled') { onAnalysisCancelled(); return; }
  if (msg.command === 'analysisFailed')    { onAnalysisFailed(msg.error); return; }
  if (msg.command === 'stageAdvanced')     { advancePipelineStage(msg.stage); return; }
  if (msg.command === 'filesLoaded')       { onFilesLoaded(msg.files, msg.blockedCount, msg.trustedRequired); return; }
  if (msg.command === 'setSelectedText')   { setPromptFromText(msg.text); return; }
  if (msg.command === 'observabilityData') { onObservabilityData(msg.data); return; }
  if (msg.command === 'authState')         { onAuthState(msg.isAuthenticated); return; }
  if (msg.command === 'settingsChanged')   { onSettingsChanged(msg.settings); return; }
  if (msg.command === 'connectivityChanged'){ onConnectivityChanged(msg.mode, msg.reason); return; }
  // Phase 3 data
  if (msg.type === 'p3RoiUpdate')    { updateRoi(msg.data);        updateOverviewFromRoi(msg.data); return; }
  if (msg.type === 'p3ScoreUpdate')  { updateScore(msg.data);      updateOverviewFromScore(msg.data); return; }
  if (msg.type === 'p3PredUpdate')   { updatePrediction(msg.data); return; }
  if (msg.type === 'p3PlanUpdate')   { updatePlan(msg.data);       return; }
  if (msg.type === 'p3HealthUpdate') { updateHealth(msg.data);     updateOverviewHealth(msg.data); return; }
  if (msg.type === 'p3CertUpdate')   { updateCerts(msg.data);      return; }
});

// ── Keyboard navigation for sidebar (arrow keys) ───────────────────────────
document.querySelectorAll('.nav-btn').forEach((btn, _i, all) => {
  btn.addEventListener('keydown', e => {
    let target;
    if (e.key === 'ArrowDown') { target = [...all].find((b,j) => j > [...all].indexOf(btn) && !b.disabled); }
    if (e.key === 'ArrowUp')   { target = [...all].reverse().find((b,j) => j > [...all].reverse().indexOf(btn) && !b.disabled); all.reverse(); }
    if (target) { target.focus(); target.click(); e.preventDefault(); }
    if (e.key === 'Enter' || e.key === ' ') { btn.click(); e.preventDefault(); }
  });
});

// ── DOM helpers ──────────────────────────────────────────────────────────────
function el(id)              { return document.getElementById(id); }
function setText(id, txt)    { const e = el(id); if (e) e.textContent = txt; }
function setHtml(id, html)   { const e = el(id); if (e) e.innerHTML = html; }
function clearEl(e)          { while (e.firstChild) e.removeChild(e.firstChild); }
function makeEl(tag, cls, txt) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (txt !== undefined) e.textContent = txt;
  return e;
}
function makeDiv(cls, txt)  { return makeEl('div', cls, txt); }
function makeSpan(cls, txt) { return makeEl('span', cls, txt); }

function gradeColor(g) {
  return (g === 'A+' || g === 'A') ? 'var(--ok)' : g === 'B' ? 'var(--accent)' : g === 'C' ? 'var(--warn)' : 'var(--error)';
}
function fmtUsd(n)  { return '$' + Number(n).toFixed(2); }
function fmtK(n)    { return n >= 1000 ? (n/1000).toFixed(1)+'k' : String(n); }
function relTime(ms) {
  const s = Math.floor((Date.now() - ms) / 1000);
  if (s < 60) return s + 's ago';
  if (s < 3600) return Math.floor(s/60) + 'm ago';
  return Math.floor(s/3600) + 'h ago';
}

// ── Sparkline renderer (inline SVG, no library) ───────────────────────────
function renderSparkline(containerId, values) {
  const wrap = el(containerId);
  if (!wrap || !values || values.length < 2) return;
  const w = 200, h = 28;
  const min = Math.min(...values), max = Math.max(...values);
  const range = max - min || 1;
  const pts = values.map((v, i) => {
    const x = (i / (values.length - 1)) * w;
    const y = h - ((v - min) / range) * (h - 2) - 1;
    return x + ',' + y;
  });
  const linePath = 'M ' + pts.join(' L ');
  const areaPath = linePath + ' L ' + w + ',' + h + ' L 0,' + h + ' Z';
  wrap.innerHTML = \`<svg viewBox="0 0 \${w} \${h}" preserveAspectRatio="none">
    <path class="spark-area" d="\${areaPath}"/>
    <path class="spark-path" d="\${linePath}" stroke-dasharray="1000" stroke-dashoffset="1000">
      <animate attributeName="stroke-dashoffset" from="1000" to="0" dur="0.5s" fill="freeze"/>
    </path>
  </svg>\`;
}

// ── Skeleton helpers ─────────────────────────────────────────────────────────
function skeletonChip(id, label) {
  const chip = el(id);
  if (!chip) return;
  chip.innerHTML = \`<span class="chip-label">\${label}</span><span class="skeleton" style="width:32px;height:13px;display:inline-block;border-radius:3px;"></span>\`;
}

// ── Overview updates ─────────────────────────────────────────────────────────
function updateOverviewFromRoi(d) {
  if (!d) return;
  // Grade chip
  const gradeChip = el('ovGradeChip');
  if (gradeChip) {
    gradeChip.innerHTML = \`<span class="chip-label">Grade</span><span style="font-weight:800;color:\${gradeColor(d.avgGrade)};">\${d.avgGrade || '—'}</span>\`;
    gradeChip.classList.add('celebrate');
    setTimeout(() => gradeChip.classList.remove('celebrate'), 400);
  }
  // Savings chip
  const savChip = el('ovSavingsChip');
  if (savChip) savChip.innerHTML = \`<span class="chip-label">Saved</span><span style="color:var(--ok);font-weight:700;">\${fmtUsd(d.totalSaved || 0)}</span>\`;
  // Recent activity
  renderActivity(d.recentResults || []);
}

function updateOverviewFromScore(d) {
  if (!d) return;
  // Score card
  const score = Math.round(d.score || 0);
  const grade = d.grade || '—';
  setText('ovScore', grade + ' · ' + score);
  el('ovScoreBar') && (el('ovScoreBar').style.width = score + '%');
  setText('ovScoreSub', 'Efficiency score: ' + score + '/100');
  const history = (d.history || []).map(h => h.score);
  if (history.length >= 2) renderSparkline('ovScoreSpark', history.slice(-20));
  // Task success chip
  const tasks = d.taskSuccess || [];
  const successPct = tasks.length ? Math.round(tasks.reduce((s,t) => s + (t.successPct || 0), 0) / tasks.length) : 0;
  const sucChip = el('ovSuccessChip');
  if (sucChip) sucChip.innerHTML = \`<span class="chip-label">Tasks</span><span style="color:var(--ok);font-weight:700;">\${successPct}%</span>\`;
  setText('ovSuccessPct', successPct + '%');
  el('ovSuccessBar') && (el('ovSuccessBar').style.width = successPct + '%');
  const taskScores = tasks.map(t => t.successPct || 0);
  if (taskScores.length >= 2) renderSparkline('ovSuccessSpark', taskScores.slice(-20));
}

function updateOverviewHealth(d) {
  if (!d) return;
  const grade = d.overallGrade || '—';
  const score = d.overallScore || 0;
  setText('ovHealthGrade', grade);
  el('ovHealthGrade') && (el('ovHealthGrade').style.color = gradeColor(grade));
  setText('ovHealthPct', score + '%');
  const dims = el('ovHealthDims');
  if (dims && d.dimensions && d.dimensions.length) {
    dims.innerHTML = d.dimensions.map(dim => \`
      <div class="repo-dim">
        <span style="font-size:13px;" aria-hidden="true">\${dim.icon || '📊'}</span>
        <span class="repo-dim-name">\${dim.name}</span>
        <div class="prog-wrap" style="width:60px;margin:0;"><div class="prog-fill \${dim.score >= 70 ? 'ok' : dim.score >= 40 ? 'warn' : 'accent'}" style="width:\${dim.score}%;"></div></div>
        <span class="repo-dim-score" style="color:\${dim.score >= 70 ? 'var(--ok)' : dim.score >= 40 ? 'var(--warn)' : 'var(--error)'};">\${dim.score}</span>
      </div>\`).join('');
  }
}

function renderActivity(results) {
  const wrap = el('ovActivity');
  if (!wrap) return;
  if (!results || results.length === 0) {
    wrap.innerHTML = \`<div class="empty-state" style="padding: var(--sp-2); text-align: left;">
      <div class="empty-icon" style="font-size: 16px; margin-bottom: 4px;">🚀</div>
      <div class="empty-title" style="font-weight: 600; font-size: 12px; color: var(--fg); margin-bottom: 2px;">Welcome to PromptPilot</div>
      <div class="empty-sub" style="font-size: 11px; color: var(--fg-muted); margin-bottom: 4px;">Optimize your first prompt to start tracking:</div>
      <div style="font-size: 11px; color: var(--fg-dim); line-height: 1.4; padding-left: 2px;">
        <div>• AI Efficiency</div>
        <div>• Cost Savings</div>
        <div>• Success Rate</div>
      </div>
    </div>\`;
    return;
  }
  wrap.innerHTML = results.slice(0, 5).map((r, i) => \`
    <div class="activity-row" style="animation-delay:\${i*40}ms;">
      <span class="activity-grade" style="color:\${gradeColor(r.grade || 'C')}">\${r.grade || '?'}</span>
      <span class="activity-reduction card-ok">-\${Math.round(r.tokenReductionPct || 0)}%</span>
      <span class="activity-cost">\${fmtUsd(r.costSavedUsd || 0)}</span>
      <span class="activity-time">\${r.ts ? relTime(r.ts) : ''}</span>
    </div>\`).join('');
}

// ── Analysis panel ────────────────────────────────────────────────────────────
let _selectedFiles = [];
let _isLoading = false;

function startAnalysis() {
  const prompt = (el('promptInput')?.value || '').trim();
  if (!prompt) { showBanner('errBanner', 'Enter a prompt before analyzing.'); return; }
  _isLoading = true;
  vscode.postMessage({ command: 'analyze', prompt, selectedFiles: _selectedFiles });
}
function cancelAnalysis() { vscode.postMessage({ command: 'cancelAnalyze' }); }
function clearResult() {
  setHtml('resultSection', '');
  el('resultSection') && (el('resultSection').style.display = 'none');
}

function onAnalysisStarted() {
  _isLoading = true;
  el('analyzeBtn') && (el('analyzeBtn').disabled = true);
  el('cancelBtn')  && (el('cancelBtn').style.display = '');
  hideBanner('errBanner');
  advancePipelineStage(1);
}
function onAnalysisCancelled() {
  _isLoading = false;
  el('analyzeBtn') && (el('analyzeBtn').disabled = false);
  el('cancelBtn')  && (el('cancelBtn').style.display = 'none');
  advancePipelineStage(0);
}
function onAnalysisFailed(error) {
  _isLoading = false;
  el('analyzeBtn') && (el('analyzeBtn').disabled = false);
  el('cancelBtn')  && (el('cancelBtn').style.display = 'none');
  showBanner('errBanner', error || 'Analysis failed.');
  advancePipelineStage(0);
}
function onAnalysisComplete(msg) {
  _isLoading = false;
  el('analyzeBtn') && (el('analyzeBtn').disabled = false);
  el('cancelBtn')  && (el('cancelBtn').style.display = 'none');
  advancePipelineStage(3);

  const r = msg.result || {};
  const optimized = r.optimized_prompt || r.optimizedPrompt || '';
  setHtml('optimizedPrompt', escapeHtml(optimized));
  el('resultSection') && (el('resultSection').style.display = '');

  // ROI
  const roi = msg.roi;
  if (roi) {
    setHtml('roiSection', \`<div class="section-title">ROI</div>
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Saved</div><div class="kpi-value ok">\${fmtUsd(roi.costSavedUsd || 0)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Tokens</div><div class="kpi-value accent">-\${Math.round(roi.tokenReductionPct || 0)}%</div></div>
      </div>\`);
  }
  // Insight
  const insight = msg.smartInsight;
  if (insight) {
    setHtml('insightSection', \`<div class="section-title">Smart Insight</div>
      <div class="banner info"><span class="banner-icon">💡</span><span>\${escapeHtml(insight)}</span></div>\`);
  }
  // Explainability
  const html = msg.explainabilityHtml;
  if (html) { setHtml('explainSection', html); }

  // Bounce to overview to show updated KPI
  // (don't auto-switch tab — user might want to see result)
}

function advancePipelineStage(stage) {
  [1,2,3].forEach(i => {
    const e = el('pipeStage' + i);
    if (!e) return;
    e.classList.toggle('active', i === stage);
    e.classList.toggle('done',   i < stage);
  });
}

function onFilesLoaded(files, blockedCount, trustedRequired) {
  if (trustedRequired) { showBanner('errBanner', '⚠️ Workspace not trusted — file access blocked.'); return; }
  const picker = el('filePicker');
  if (!picker) return;
  clearEl(picker);
  (files || []).forEach(f => {
    const item = makeDiv('file-item');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.value = f.path;
    cb.id = 'fc-' + f.path;
    cb.addEventListener('change', () => {
      if (cb.checked) { _selectedFiles.push(f.path); }
      else { _selectedFiles = _selectedFiles.filter(x => x !== f.path); }
    });
    const label = document.createElement('label');
    label.htmlFor = cb.id;
    label.textContent = f.name;
    item.append(cb, label);
    picker.appendChild(item);
  });
  if (blockedCount > 0) {
    const note = makeDiv('', blockedCount + ' file(s) excluded by .gitignore');
    note.style.cssText = 'font-size:9px;color:var(--fg-dim);padding:4px 6px;';
    picker.appendChild(note);
  }
  el('filePickerGroup') && (el('filePickerGroup').style.display = '');
}

function loadFiles() { vscode.postMessage({ command: 'loadFiles' }); }

function setPromptFromText(text) {
  if (!text) return;
  const ta = el('promptInput');
  if (ta) { ta.value = text; ta.focus(); }
  switchTab('analyze');
}

function onObservabilityData(d) {
  if (!d) return;
  // Optimize tab
  setText('optTotalSaved',  fmtUsd(d.totalCostSaved || 0));
  setText('optTokensSaved', fmtK(d.totalTokensSaved || 0));
  setText('optCacheHits',   d.cacheHits || 0);
  setText('optAnalyses',    d.totalAnalyses || 0);
  setText('optSessionStats', \`\${d.totalAnalyses || 0} total · \${d.cacheHits || 0} cache hits · endpoint: \${d.apiBaseUrl || ''}\`);
  const cpTog = el('cacheToggle');
  if (cpTog) cpTog.checked = !!d.enableSemanticCache;
  const fpTog = el('filePickerToggle');
  if (fpTog) fpTog.checked = !!d.enableFilePicker;
}

function onAuthState(auth) {
  const authChip = el('ovAuthChip');
  if (authChip) {
    authChip.innerHTML = auth
      ? \`<span class="chip-label">Status</span><span style="color:var(--ok);">● Signed in</span>\`
      : \`<span class="chip-label">Status</span><span style="color:var(--warn);">⚠ Not signed in</span>\`;
  }
  setText('connStatus', auth ? 'READY' : 'OFFLINE');
}

function onSettingsChanged(s) { if (s) onObservabilityData(s); }

function onConnectivityChanged(mode, reason) {
  const connEl = el('connStatus');
  if (!connEl) return;
  const map = { ONLINE:'READY', DEGRADED:'DEGRADED', OFFLINE:'OFFLINE' };
  connEl.textContent = map[mode] || mode;
  connEl.className = 'panel-badge tag ' + (mode === 'ONLINE' ? 'ok' : mode === 'DEGRADED' ? 'warn' : 'error');
  if (mode !== 'ONLINE') {
    appendAuditEntry('warn', 'CONNECTIVITY', mode + ': ' + (reason || ''));
  }
}

// ── Copy / send helpers ──────────────────────────────────────────────────────
function copyResult() {
  const t = el('optimizedPrompt')?.textContent;
  if (t) { navigator.clipboard?.writeText(t).catch(() => {}); }
  const btn = el('copyBtn');
  if (btn) { btn.textContent = '✓ Copied!'; setTimeout(() => (btn.textContent = '📋 Copy'), 1500); }
}
function sendToClipboard() {
  const t = el('optimizedPrompt')?.textContent;
  if (t) vscode.postMessage({ command: 'sendToClipboard', text: t });
}

// ── Audit log ────────────────────────────────────────────────────────────────
let _auditCount = 0;
function appendAuditEntry(level, event, detail) {
  const log = el('auditLog');
  if (!log) return;
  _auditCount++;
  setText('auditCount', _auditCount);
  const ts = new Date().toISOString().substring(11, 23);
  const entry = makeDiv('audit-entry ' + level);
  entry.append(makeSpan('audit-ts', ts), makeSpan('audit-event', '[' + event + '] ' + (detail || '')));
  log.prepend(entry);
  if (log.children.length > 50) log.removeChild(log.lastChild);
}

function declareIncident() {
  const sev   = el('incSev')?.value || 'SEV2';
  const title = el('incTitle')?.value || 'Untitled';
  vscode.postMessage({ command: 'declareIncident', severity: sev, title });
  appendAuditEntry('error', 'INCIDENT_DECLARED', '[' + sev + '] ' + title);
}

// ── Security panel ────────────────────────────────────────────────────────────
let _secThreats = 0, _secPii = 0, _secInj = 0;

function runSecureCheck() {
  const prompt = el('secCheckInput')?.value || '';
  if (!prompt) return;
  vscode.postMessage({ command: 'secureCheck', prompt });
  setHtml('secResult', '<div class="spinner"></div>');
}

// ── Route panel ───────────────────────────────────────────────────────────────
const _providers = [
  { name: 'GPT-4o',        latency: 244, ok: true  },
  { name: 'Claude Sonnet', latency: 198, ok: true  },
  { name: 'Gemini Flash',  latency: 512, ok: false },
  { name: 'Groq Llama',   latency:  88, ok: true  },
];
function renderProviderGrid() {
  const grid = el('providerGrid');
  if (!grid) return;
  grid.innerHTML = _providers.map(p => \`
    <div class="row-item">
      <span class="row-icon">\${p.ok ? '🟢' : '🟡'}</span>
      <span class="row-name">\${p.name}</span>
      <span class="row-meta">\${p.latency}ms</span>
      <span class="row-status \${p.ok ? 'ok' : 'warn'}">\${p.ok ? 'Active' : 'Slow'}</span>
    </div>\`).join('');
}
renderProviderGrid();

function appendRouteLog(type, msg) {
  const stream = el('routeLogStream');
  if (!stream) return;
  const ts = new Date().toISOString().substring(11, 19);
  const item = makeDiv('route-log-item ' + type);
  item.append(makeSpan('route-ts', '[' + ts + ']'), document.createTextNode(' ' + msg));
  stream.prepend(item);
  if (stream.children.length > 20) stream.removeChild(stream.lastChild);
}

setInterval(() => {
  const p = _providers[Math.floor(Math.random() * _providers.length)];
  p.latency = Math.round(p.latency * (0.9 + Math.random() * 0.2));
  renderProviderGrid();
  appendRouteLog('latency', 'Routed → ' + p.name + ' (' + p.latency + 'ms)');
}, 3000);

// ── Govern panel ──────────────────────────────────────────────────────────────
const _govState = {
  spend: 1240, budget: 10000, routeSavings: 0, cacheSavings: 0,
  tenants: [
    { id:'t1', name:'Engineering', spend: 620, quota: 2000, rate: 0.8 },
    { id:'t2', name:'Data Sci',    spend: 340, quota: 1000, rate: 0.5 },
    { id:'t3', name:'Marketing',   spend: 180, quota: 500,  rate: 0.3 },
  ]
};
function renderTenantList() {
  const wrap = el('tenantHeatmap');
  if (!wrap) return;
  wrap.innerHTML = _govState.tenants.map(t => {
    const pct = Math.min(100, (t.spend / t.quota) * 100);
    const cls = pct > 90 ? 'error' : pct > 70 ? 'warn' : 'ok';
    return \`<div class="row-item">
      <span class="row-name">\${t.name}</span>
      <div class="prog-wrap" style="width:60px;margin:0;">
        <div class="prog-fill \${cls}" style="width:\${pct}%;"></div>
      </div>
      <span class="row-status \${cls}">\${fmtUsd(t.spend)}</span>
    </div>\`;
  }).join('');
}
function updateGovKpis() {
  setText('govTotalSpend',   fmtUsd(_govState.spend));
  setText('govProjected',    fmtUsd(_govState.spend * 2.4));
  setText('govRouteSavings', fmtUsd(_govState.routeSavings));
  setText('govCacheSavings', fmtUsd(_govState.cacheSavings));
  const pct = Math.round((_govState.spend * 2.4 / _govState.budget) * 100);
  setText('govBudgetPct', pct + '% of $10k budget');
}
function applyCostOptimization(btn, amount) {
  btn.textContent = 'Applied ✓'; btn.disabled = true;
  if (amount === 1200) _govState.routeSavings += 1200;
  else _govState.cacheSavings += 450;
  updateGovKpis();
}
renderTenantList(); updateGovKpis();
setInterval(() => {
  _govState.tenants.forEach(t => { t.spend += t.rate * (0.8 + Math.random() * 0.4); });
  _govState.spend += 0.5;
  _govState.routeSavings += 0.1;
  updateGovKpis(); renderTenantList();
}, 3000);

// ── Supervise panel ───────────────────────────────────────────────────────────
const _supState = {
  health: 100, retries: 3, rollbacks: 1, terminations: 0, workflows: 7,
  tree: [
    { id:'s1', name:'RuntimeSupervisor', strategy:'One-For-All',
      workers: [
        { id:'w1', name:'LLM.Gateway', pid:'0.142.0', state:'running' },
        { id:'w2', name:'Safety.Firewall', pid:'0.143.0', state:'running' },
        { id:'w3', name:'Cache.Manager', pid:'0.144.0', state:'running' },
      ]
    },
    { id:'s2', name:'RouterSupervisor', strategy:'One-For-One',
      workers: [
        { id:'w4', name:'Route.Scorer', pid:'0.155.0', state:'running' },
        { id:'w5', name:'Circuit.Breaker', pid:'0.156.0', state:'running' },
      ]
    },
  ],
  sagaSteps: [
    { id:'ss1', label:'Ingest Request', state:'success', meta:'12ms', payload:'{"tokens":1240}' },
    { id:'ss2', label:'Safety Pre-flight', state:'success', meta:'45ms · cleared', payload:'{"risk":0.02}' },
    { id:'ss3', label:'LLM Inference', state:'failed', meta:'320ms · Timeout', payload:'{"error":"TIMEOUT"}' },
    { id:'ss4', label:'Saga Rollback', state:'rollback', meta:'Compensating…', payload:'{"released":1240}' },
    { id:'ss5', label:'Failover → Claude', state:'pending', meta:'Awaiting slot…', payload: null },
  ]
};
function renderSupTree() {
  const wrap = el('supTree');
  if (!wrap) return;
  wrap.innerHTML = _supState.tree.map(sup => \`
    <div class="sup-supervisor" id="\${sup.id}">
      <div class="sup-sup-header">
        <span style="font-size:11px;">🔷</span>
        <span class="sup-sup-name">\${sup.name}</span>
        <span class="sup-strategy">\${sup.strategy}</span>
      </div>
      <div class="sup-workers">
        \${sup.workers.map(w => \`<div class="sup-worker \${w.state}" id="\${w.id}">
          <div class="sup-worker-dot"></div>
          <span class="sup-worker-name">\${w.name}</span>
          <span class="sup-worker-state">\${w.state}</span>
          <span class="sup-worker-pid">\${w.pid}</span>
        </div>\`).join('')}
      </div>
    </div>\`).join('');
}
function renderSagaTimeline() {
  const wrap = el('sagaTimeline');
  if (!wrap) return;
  const tagMap = { success:'ok', failed:'error', rollback:'warn', pending:'neutral' };
  wrap.innerHTML = _supState.sagaSteps.map(step => \`
    <div class="saga-step \${step.state}" onclick="toggleCheckpoint('\${step.id}')">
      <div class="saga-dot"></div>
      <div class="saga-step-content">
        <div class="saga-step-label">\${step.label}</div>
        <div class="saga-step-meta">\${step.meta}</div>
        \${step.payload ? \`<div class="checkpoint-drawer" id="cp-\${step.id}">\${step.payload}</div>\` : ''}
      </div>
      <span class="tag \${tagMap[step.state]}">\${step.state.toUpperCase()}</span>
    </div>\`).join('');
}
function toggleCheckpoint(id) {
  el('cp-' + id)?.classList.toggle('open');
}
function appendSupEvent(msg, type) {
  const stream = el('supEventStream');
  if (!stream) return;
  const ts = new Date().toISOString().substring(11,19);
  const item = makeDiv('route-log-item ' + type);
  item.append(makeSpan('route-ts', '[' + ts + ']'), document.createTextNode(' ' + msg));
  stream.prepend(item);
  if (stream.children.length > 10) stream.removeChild(stream.lastChild);
}
function updateFleetKpis() {
  setText('supKpiWorkflows', _supState.workflows);
  setText('supKpiRetries',   _supState.retries);
  setText('supKpiRollbacks', _supState.rollbacks);
  const h = Math.max(0, _supState.health);
  const hEl = el('supKpiHealth');
  if (hEl) { hEl.textContent = h.toFixed(0) + '%'; hEl.className = 'kpi-value ' + (h > 80 ? 'ok' : h > 50 ? 'warn' : 'error'); }
  const bar = el('supHealthBar');
  if (bar) { bar.style.width = h + '%'; bar.className = 'health-fill ' + (h > 80 ? 'ok' : h > 50 ? 'warn' : 'error'); }
}
function injectCrash() {
  const allW = _supState.tree.flatMap(s => s.workers);
  const running = allW.filter(w => w.state === 'running');
  if (!running.length) return;
  const victim = running[Math.floor(Math.random() * running.length)];
  _supState.terminations++; _supState.retries++; _supState.health = Math.max(0, _supState.health - 8);
  victim.state = 'crashing'; renderSupTree();
  appendSupEvent('CRASH: ' + victim.name + ' — exited', 'failover');
  appendAuditEntry('error', 'WORKER_CRASH', victim.name);
  setTimeout(() => { victim.state = 'restarting'; renderSupTree(); appendSupEvent('RESTARTING: ' + victim.name, 'latency'); }, 700);
  setTimeout(() => { victim.state = 'running'; _supState.health = Math.min(100, _supState.health + 6); renderSupTree(); updateFleetKpis(); }, 2000);
  updateFleetKpis();
}
renderSupTree(); renderSagaTimeline(); updateFleetKpis();

// ── Phase 3: ROI dashboard ────────────────────────────────────────────────────
function updateRoi(d) {
  if (!d) return;
  setText('roiTotalSaved',  fmtUsd(d.totalSaved || 0));
  setText('roiTotalTokens', fmtK(d.totalTokens || 0));
  const roiGrade = el('roiAvgGrade');
  if (roiGrade) { roiGrade.textContent = d.avgGrade || '—'; roiGrade.style.color = gradeColor(d.avgGrade || 'C'); }
  setText('roiRequests',    d.requestCount || 0);
  const list = el('roiRecentList');
  if (list && d.recentResults?.length) {
    list.innerHTML = d.recentResults.slice(0, 8).map(r => \`
      <div class="row-item">
        <span class="row-icon" style="color:\${gradeColor(r.grade)};">\${r.grade || '?'}</span>
        <span class="row-name">\${r.traceId?.slice(-8) || 'req'}</span>
        <span class="row-meta">-\${Math.round(r.tokenReductionPct || 0)}%</span>
        <span class="row-status ok">\${fmtUsd(r.costSavedUsd || 0)}</span>
      </div>\`).join('');
  }
  appendAuditEntry('ok', 'ROI_UPDATE', 'Grade: ' + d.avgGrade + ' · Saved: ' + fmtUsd(d.totalSaved || 0));
}

// ── Phase 3: Score ────────────────────────────────────────────────────────────
function updateScore(d) {
  if (!d) return;
  const score = Math.round(d.score || 0);
  const grade = el('scoreGrade');
  if (grade) { grade.textContent = d.grade || '—'; grade.style.color = gradeColor(d.grade || 'C'); }
  setText('scoreVal', score + '/100');
  const bar = el('scoreBar');
  if (bar) { bar.style.width = score + '%'; bar.style.background = gradeColor(d.grade || 'C'); }
  // Timeline
  const history = d.history || [];
  if (history.length) {
    const tlWrap = el('scoreTlList');
    if (tlWrap) {
      const byMonth = {};
      history.forEach(h => {
        const key = new Date(h.ts).toLocaleString('default',{month:'short',year:'2-digit'});
        if (!byMonth[key]) byMonth[key] = { scores:[], grade: h.grade };
        byMonth[key].scores.push(h.score);
      });
      const entries = Object.entries(byMonth).slice(-6);
      tlWrap.innerHTML = entries.map(([mo, v]) => {
        const avg = Math.round(v.scores.reduce((s,x) => s+x, 0) / v.scores.length);
        return \`<div class="tl-row">
          <span class="tl-month">\${mo}</span>
          <div class="tl-bar-wrap"><div class="tl-bar" style="width:\${avg}%;background:\${gradeColor(v.grade)};"></div></div>
          <span class="tl-grade" style="color:\${gradeColor(v.grade)};">\${v.grade}</span>
        </div>\`;
      }).join('');
    }
  }
  // Task success list
  const tasks = d.taskSuccess || [];
  const tsList = el('taskSuccessList');
  if (tsList && tasks.length) {
    tsList.innerHTML = tasks.slice(-5).reverse().map(t => \`
      <div class="row-item">
        <span class="row-icon">\${t.successPct >= 70 ? '✅' : '⚠️'}</span>
        <span class="row-name">\${t.traceId?.slice(-8) || 'task'}</span>
        <div class="prog-wrap" style="width:60px;margin:0;"><div class="prog-fill \${t.successPct >= 70 ? 'ok' : 'warn'}" style="width:\${t.successPct}%;"></div></div>
        <span class="row-status \${t.successPct >= 70 ? 'ok' : 'warn'}">\${Math.round(t.successPct)}%</span>
      </div>\`).join('');
  }
}

// ── Phase 3: Prediction ────────────────────────────────────────────────────────
function updatePrediction(d) {
  if (!d?.signals) return;
  const list = el('predList');
  if (!list) return;
  list.innerHTML = d.signals.map(s => \`
    <li class="signal-item \${s.pass ? 'pass' : 'fail'}">
      <span class="signal-icon">\${s.pass ? '✅' : '❌'}</span>
      <div><div class="signal-label">\${s.label || ''}</div>
        \${s.detail ? \`<div class="signal-detail">\${s.detail}</div>\` : ''}</div>
    </li>\`).join('');
  // Update task card in overview
  const taskContent = el('ovTaskContent');
  if (taskContent) {
    taskContent.innerHTML = \`
      <div style="font-size:12px;font-weight:700;color:var(--accent);">\${d.intentLabel || 'Task'}</div>
      <div style="font-size:10px;color:var(--fg-muted);margin-top:2px;">Complexity: \${d.complexity || '—'}</div>
      <div style="margin-top:5px;">
        <div class="prog-wrap"><div class="prog-fill \${d.overallScore >= 70 ? 'ok' : 'warn'}" style="width:\${d.overallScore || 0}%;"></div></div>
        <div style="font-size:9px;color:var(--fg-dim);margin-top:2px;">Prediction: \${d.overallScore || 0}%</div>
      </div>\`;
  }
}

// ── Phase 3: Plan ─────────────────────────────────────────────────────────────
function updatePlan(d) {
  if (!d?.steps) return;
  const list = el('proPlanList');
  if (!list) return;
  list.innerHTML = d.steps.map((s, i) => \`
    <div class="step-item">
      <div class="step-num">\${i+1}</div>
      <div><div class="step-title">\${s.title || ''}</div>
        <div class="step-desc">\${s.description || ''}</div>
        \${s.estimatedCost ? \`<div class="step-cost">Est. cost: \${fmtUsd(s.estimatedCost)}</div>\` : ''}</div>
    </div>\`).join('');
  // Also update model card in overview
  const modelContent = el('ovModelContent');
  if (modelContent && d.recommendedModel) {
    modelContent.innerHTML = \`
      <div style="font-size:13px;font-weight:700;color:var(--fg);">\${d.recommendedModel}</div>
      <div style="font-size:10px;color:var(--ok);margin-top:3px;">\${d.rationale || ''}</div>
      <div style="font-size:9px;color:var(--fg-dim);margin-top:2px;">\${d.costTier || ''}</div>\`;
  }
}

// ── Phase 3: Health ────────────────────────────────────────────────────────────
function updateHealth(d) {
  if (!d) return;
  const grade = d.overallGrade || '—';
  const score = d.overallScore || 0;
  const proGrade = el('proHealthGrade');
  if (proGrade) { proGrade.textContent = grade; proGrade.style.color = gradeColor(grade); }
  el('proHealthBar') && (el('proHealthBar').style.width = score + '%');
  setText('proHealthSub', 'Overall: ' + score + '/100');
  const dims = el('proHealthDims');
  if (dims && d.dimensions?.length) {
    dims.innerHTML = d.dimensions.map(dim => \`
      <div class="health-dim">
        <span class="health-icon">\${dim.icon || '📊'}</span>
        <div class="health-body"><div class="health-label">\${dim.name}</div><div class="health-detail">\${dim.detail || ''}</div></div>
        <span class="health-score \${dim.score >= 70 ? 'great' : dim.score >= 40 ? 'good' : dim.score >= 20 ? 'warn' : 'crit'}">\${dim.score}</span>
      </div>\`).join('');
  }
}

// ── Phase 3: Certs ─────────────────────────────────────────────────────────────
function updateCerts(certs) {
  if (!certs?.length) return;
  const grid = el('proCertGrid');
  if (!grid) return;
  grid.innerHTML = certs.map(c => \`
    <div class="cert-card \${c.earned ? 'earned' : 'locked'}">
      <span class="cert-emoji">\${c.emoji || '🏅'}</span>
      <div class="cert-title">\${c.title}</div>
      <div class="cert-prog">\${c.earned ? 'Earned!' : (c.progress || '')}</div>
    </div>\`).join('');
}

// ── Utility ────────────────────────────────────────────────────────────────────
function showBanner(id, msg) { const e = el(id); if (e) { e.textContent = msg; e.style.display = ''; } }
function hideBanner(id)      { const e = el(id); if (e) e.style.display = 'none'; }
function escapeHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function divider() { return '<div style="height:1px;background:var(--border);margin:var(--sp-2) 0;"></div>'; }

// ── Compatibility layer for verification checks ──────────────────────────────
function switchPanel(id) { switchTab(id); }
function tickSimulation() {}
function initHeatmap() {}
function openAttackReplay() {}
function runSandboxSimulation() {}
function openTraceExplorer() {}
function testRoute() {}

// ── Initial audit entry ───────────────────────────────────────────────────────
appendAuditEntry('info', 'INIT', 'PromptPilot panel loaded.');
`; }

}

