import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createVscodeMock, createMockWebviewView, createMockExtensionContext } from '../helpers/vscodeMock';
import { useStore } from '../../src/store';
import * as vscode from 'vscode';

const vscodeState = vi.hoisted(() => ({
  isTrusted: true,
  workspaceFolders: [],
  workspaceFiles: [],
  configuration: {},
  asRelativePath: (uri: { fsPath?: string } | string) => (typeof uri === 'string' ? uri : uri.fsPath ?? String(uri)),
  showInputBoxValue: undefined,
  activeTextEditor: null,
  registeredCommands: new Map<string, (...args: unknown[]) => unknown>(),
  executedCommands: [] as Array<{ id: string; args: unknown[] }>,
  registeredCodeLensProviders: [] as Array<{ selector: unknown; provider: unknown }>,
  registeredWebviewProviders: [] as Array<{ viewId: string; provider: unknown }>,
  chatParticipants: [] as Array<unknown>,
  statusBarItems: [] as Array<unknown>,
  informationMessages: [] as Array<{ message: string; items: string[] }>,
  warningMessages: [] as Array<{ message: string; items: string[] }>,
  webviewMessageListeners: [] as Array<(message: unknown) => void | Promise<void>>,
  webviewPostedMessages: [] as unknown[],
  configChanges: [] as Array<(event: { affectsConfiguration: (section: string) => boolean }) => void>,
  findFilesCalls: [] as Array<{ include: string; exclude: string; maxResults: number }>,
}));
const apiMock = vi.hoisted(() => ({
  apiService: {
    analyzePrompt: vi.fn(),
    getWorkspaceContext: vi.fn(),
  },
}));

vi.mock('vscode', () => createVscodeMock(vscodeState as never));
vi.mock('../../src/api', () => apiMock);

import { AnalysisPanelProvider } from '../../src/panels/AnalysisPanel';

let mockContext: vscode.ExtensionContext;

function resetState(): void {
  Object.assign(vscodeState, {
    isTrusted: true,
    workspaceFolders: [],
    workspaceFiles: [],
    configuration: {},
    asRelativePath: (uri: { fsPath?: string } | string) => (typeof uri === 'string' ? uri : uri.fsPath ?? String(uri)),
    showInputBoxValue: undefined,
    activeTextEditor: null,
    registeredCommands: new Map<string, (...args: unknown[]) => unknown>(),
    executedCommands: [] as Array<{ id: string; args: unknown[] }>,
    registeredCodeLensProviders: [] as Array<{ selector: unknown; provider: unknown }>,
    registeredWebviewProviders: [] as Array<{ viewId: string; provider: unknown }>,
    chatParticipants: [] as Array<unknown>,
    statusBarItems: [] as Array<unknown>,
    informationMessages: [] as Array<{ message: string; items: string[] }>,
    warningMessages: [] as Array<{ message: string; items: string[] }>,
    webviewMessageListeners: [] as Array<(message: unknown) => void | Promise<void>>,
    webviewPostedMessages: [],
    configChanges: [],
    findFilesCalls: [],
  });
  mockContext = createMockExtensionContext();
  useStore.getState().reset();
  vi.clearAllMocks();
}

describe('AnalysisPanelProvider', () => {
  beforeEach(() => {
    resetState();
  });

  it('blocks workspace file enumeration in untrusted workspaces', async () => {
    vscodeState.isTrusted = false;
    vscodeState.workspaceFolders = [{ uri: { fsPath: 'c:/repo-a' } }];

    const panel = new AnalysisPanelProvider({ fsPath: 'c:/ext' } as never, mockContext);
    const webview = createMockWebviewView();

    panel.resolveWebviewView(webview.view as never, {} as never, { isCancellationRequested: false, onCancellationRequested: () => ({ dispose: () => undefined }) } as never);
    await webview.fireMessage({ command: 'loadFiles' });

    expect(vscodeState.findFilesCalls).toHaveLength(0);
    expect(webview.state.webviewPostedMessages).toContainEqual({
      command: 'filesLoaded',
      files: [],
      blockedCount: 0,
      trustedRequired: true,
    });
  });

  it('loads and sorts files across multiple workspace roots', async () => {
    vscodeState.isTrusted = true;
    vscodeState.workspaceFolders = [
      { uri: { fsPath: 'c:/repo-a' } },
      { uri: { fsPath: 'c:/repo-b' } },
    ];
    vscodeState.workspaceFiles = [
      { fsPath: 'c:/repo-b/src/z.ts' },
      { fsPath: 'c:/repo-a/src/a.ts' },
      { fsPath: 'c:/repo-a/src/a.ts' },
    ];

    const panel = new AnalysisPanelProvider({ fsPath: 'c:/ext' } as never, mockContext);
    const webview = createMockWebviewView();

    panel.resolveWebviewView(webview.view as never, {} as never, { isCancellationRequested: false, onCancellationRequested: () => ({ dispose: () => undefined }) } as never);
    await webview.fireMessage({ command: 'loadFiles' });

    expect(vscodeState.findFilesCalls).toEqual([
      {
        include: '**/*',
        exclude: '**/{node_modules,.git,dist,out,coverage}/**',
        maxResults: 1000,
      },
    ]);
    expect(webview.state.webviewPostedMessages).toContainEqual({
      command: 'filesLoaded',
      files: [
        { path: 'c:/repo-a/src/a.ts', name: 'c:/repo-a/src/a.ts', relevanceScore: 0, selected: false },
        { path: 'c:/repo-a/src/a.ts', name: 'c:/repo-a/src/a.ts', relevanceScore: 0, selected: false },
        { path: 'c:/repo-b/src/z.ts', name: 'c:/repo-b/src/z.ts', relevanceScore: 0, selected: false },
      ],
      blockedCount: 0,
      trustedRequired: false,
    });
  });

  it('ignores malformed payloads before they reach the backend', async () => {
    const panel = new AnalysisPanelProvider({ fsPath: 'c:/ext' } as never, mockContext);
    const webview = createMockWebviewView();

    panel.resolveWebviewView(webview.view as never, {} as never, { isCancellationRequested: false, onCancellationRequested: () => ({ dispose: () => undefined }) } as never);
    await webview.fireMessage({ command: 'analyze', prompt: 42, selectedFiles: ['x'] });

    expect(apiMock.apiService.analyzePrompt).not.toHaveBeenCalled();
    expect(webview.state.webviewPostedMessages).not.toContainEqual({ command: 'analysisStarted' });
  });

  it('cancels in-flight analyses via the abort controller', async () => {
    const abortAwareAnalysis = vi.fn((_request, _onProgress, signal: AbortSignal) => {
      return new Promise((_resolve, reject) => {
        signal.addEventListener(
          'abort',
          () => reject(new Error('aborted')),
          { once: true }
        );
      });
    });
    apiMock.apiService.analyzePrompt.mockImplementation(abortAwareAnalysis);

    const panel = new AnalysisPanelProvider({ fsPath: 'c:/ext' } as never, mockContext);
    const webview = createMockWebviewView();

    panel.resolveWebviewView(webview.view as never, {} as never, { isCancellationRequested: false, onCancellationRequested: () => ({ dispose: () => undefined }) } as never);
    const analysisPromise = webview.fireMessage({ command: 'analyze', prompt: 'Please optimize this', selectedFiles: [] });
    await webview.fireMessage({ command: 'cancelAnalyze' });
    await analysisPromise;

    expect(abortAwareAnalysis).toHaveBeenCalledTimes(1);
    expect(webview.state.webviewPostedMessages).toContainEqual({ command: 'analysisStarted' });
    expect(
      webview.state.webviewPostedMessages.some((message) => (message as { command?: string }).command === 'analysisCancelled')
    ).toBe(true);
  });
});
