#!/usr/bin/env python3
"""Reconstruct AnalysisPanel.tsx from extracted pieces."""
import os

BASE = r"c:\Users\omkar\OneDrive\Desktop\Agent_Promte"
OUT  = os.path.join(BASE, "extension-vscode", "src", "panels", "AnalysisPanel.tsx")

# Read extracted_html.txt for the HTML template (lines 293 onward)
with open(os.path.join(BASE, "extracted_html.txt"), "r", encoding="utf-8") as f:
    extracted_lines = f.readlines()

# The HTML starts at line 293 (0-indexed: 292)
# It goes to the end of extracted_html.txt
# Then extracted_js_rest.txt has the continuation

html_lines = extracted_lines[292:]  # lines 293+ (HTML head starts)
html_content = "".join(html_lines).rstrip()

# Read the rest of the JS from extracted_js_rest.txt
with open(os.path.join(BASE, "extracted_js_rest.txt"), "r", encoding="utf-8") as f:
    js_rest = f.read().rstrip()

# The extracted_html.txt JS section ends mid-word at "stat" (line 2626)
# The js_rest starts with "case 'analysisComplete'"
# The html ends its JS at line ~2398 with the activatePipeStep function
# The JS continues from extracted_html.txt line 2399 to 2626, then js_rest continues

# Actually the html_content already includes lines 293-2626 of extracted_html.txt
# And js_rest starts with the analysisComplete handler
# The break point is: extracted_html.txt ends line 2626 with "stat" 
# and js_rest starts with "case 'analysisComplete': {"
# So extracted_html.txt line 2625 is "case 'analysisComplete': {"
# and line 2626 is "stat" (truncated "state.isAnalyzing = false;")
# We need to:
# 1. Take html_content up to but NOT including the truncated "case 'analysisComplete'" line
# 2. Then append js_rest which starts properly with that case

# Find where to cut in html_content
cut_marker = "case 'analysisComplete': {"
cut_idx = html_content.rfind(cut_marker)
if cut_idx > 0:
    # Cut just before "case 'analysisComplete'"
    html_before_cut = html_content[:cut_idx]
    # Now the js_rest provides the rest starting with "case 'analysisComplete'"
    full_html = html_before_cut + js_rest
else:
    # Fallback: just append
    print("WARNING: Could not find cut marker, appending as-is")
    full_html = html_content + "\n" + js_rest

# Now escape backticks and ${} for the template literal
# The HTML uses template literals with ${nonce} and ${webview.cspSource}
# These should remain as actual template expressions
# But backticks inside the JS (template literals in the client-side JS) need escaping

# Actually the _getHtmlForWebview uses a template literal, but the client-side JS
# also uses template literals. We need to escape client-side backticks.
# Let's replace client-side ` with \\`
# But ${nonce} and ${webview.cspSource} should stay as-is

# The simplest approach: the content from the compiled output already has the 
# template literals resolved (backticks are actual backticks, not escaped).
# In the source, they would be \` inside the outer template literal.
# And template expressions like ${id} in client-side JS would be \${id}

# Let's do the escaping:
# 1. Escape all backticks -> \`
# 2. Escape all ${ -> \${ EXCEPT the ones we want to keep (${nonce}, ${webview.cspSource})
escaped = full_html
escaped = escaped.replace("\\", "\\\\")  # escape backslashes first
escaped = escaped.replace("`", "\\`")     # escape backticks
escaped = escaped.replace("${", "\\${")   # escape template expressions

# Now un-escape the ones we want as real template expressions
escaped = escaped.replace("\\${nonce}", "${nonce}")
escaped = escaped.replace("\\${webview.cspSource}", "${webview.cspSource}")

# Build the full TypeScript source
ts_source = '''import * as vscode from 'vscode';
import { apiService } from '../api';
import { useStore, CacheEntry } from '../store';

import { workspaceService } from '../workspace/WorkspaceService';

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

  constructor(private readonly _extensionUri: vscode.Uri) {}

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

    // Push initial observability snapshot
    setTimeout(() => this._sendObservabilityData(), 400);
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

      const analysisResult = {
        id: response.request_id,
        originalPrompt: response.original_prompt,
        optimizedPrompt: response.optimized_prompt,
        tokensSaved: response.tokens_saved,
        precisionMetric: response.precision_metric ?? 0,
        complexity: response.complexity,
        selectedModel: response.selected_model,
        prunedContext: response.pruned_context,
        timestamp: Date.now(),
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

      const backendROI = response.roi_metrics ?? {
        cost_saved_usd: 0,
        tokens_saved: response.tokens_saved ?? 0,
        compression_pct: 0,
        quality_delta: 0,
        retries_avoided: 0,
      };
      const roi = useStore.getState().recordBackendROI(backendROI, false);
      this._view.webview.postMessage({
        command: 'analysisComplete',
        result: response,
        fromCache: false,
        roi,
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

  private _getHtmlForWebview(webview: vscode.Webview, nonce: string): string {
    return `''' + "PLACEHOLDER_HTML" + '''`;
  }
}
'''

# Now we need to replace PLACEHOLDER_HTML with the actual escaped HTML
# But we already prepared the escaped content above

# Actually let's build it more carefully
# Split ts_source at the PLACEHOLDER
parts = ts_source.split("PLACEHOLDER_HTML")
assert len(parts) == 2, f"Expected 2 parts, got {len(parts)}"

final = parts[0] + escaped + parts[1]

with open(OUT, "w", encoding="utf-8", newline="\n") as f:
    f.write(final)

print(f"Written {len(final)} bytes to {OUT}")
print(f"Line count: {final.count(chr(10))}")
# Verify
assert "import * as vscode" in final
assert "_getHtmlForWebview" in final
assert "switchPanel" in final
assert "tickSimulation" in final
print("All assertions passed. File restored successfully!")
