import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createMockExtensionContext, createVscodeMock } from '../helpers/vscodeMock';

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
    checkEmbeddingsCache: vi.fn(),
    analyzePrompt: vi.fn(),
  },
}));

vi.mock('vscode', () => createVscodeMock(vscodeState as never));
vi.mock('../../src/api', () => apiMock);

import { UniversalAIChatParticipant } from '../../src/participants/UniversalAIChat';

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
  vi.clearAllMocks();
}

function createStream() {
  const progressMessages: string[] = [];
  const markdownMessages: string[] = [];
  return {
    progressMessages,
    markdownMessages,
    stream: {
      progress: (message: string) => {
        progressMessages.push(message);
      },
      markdown: (message: string) => {
        markdownMessages.push(message);
      },
    },
  };
}

describe('UniversalAIChatParticipant', () => {
  beforeEach(() => {
    resetState();
  });

  it('skips workspace enumeration in untrusted workspaces', async () => {
    vscodeState.isTrusted = false;
    vscodeState.workspaceFolders = [{ uri: { fsPath: 'c:/repo' } }];

    apiMock.apiService.checkEmbeddingsCache.mockResolvedValueOnce({
      cached: false,
    });
    apiMock.apiService.analyzePrompt.mockResolvedValueOnce({
      request_id: 'r1',
      original_prompt: 'prompt',
      optimized_prompt: 'optimized',
      tokens_saved: 1,
      precision_metric: 0.5,
      complexity: 'basic',
      selected_model: 'gpt-4o',
      pruned_context: [],
      analysis_stages: {
        complexity_analysis: 'Complete',
        agent_routing: 'Complete',
        signal_extraction: 'Complete',
      },
    });

    const context = createMockExtensionContext();
    const participant = new UniversalAIChatParticipant(context);
    const { stream, progressMessages } = createStream();
    const token = {
      isCancellationRequested: false,
      onCancellationRequested: () => ({ dispose: () => undefined }),
    } as unknown as { isCancellationRequested: boolean; onCancellationRequested: () => { dispose: () => void } };

    await (participant as unknown as { handleChat: Function }).handleChat(
      { prompt: 'How do I optimize this?' },
      {} as never,
      stream,
      token
    );

    expect(vscodeState.findFilesCalls).toHaveLength(0);
    expect(progressMessages).toContain('⚠️ Workspace context not available in untrusted workspaces. Analyzing prompt only.');
  });

  it('honors cancellation tokens before backend completion', async () => {
    vscodeState.isTrusted = true;
    vscodeState.workspaceFolders = [{ uri: { fsPath: 'c:/repo-a' } }, { uri: { fsPath: 'c:/repo-b' } }];
    vscodeState.workspaceFiles = [
      { fsPath: 'c:/repo-b/src/b.ts' },
      { fsPath: 'c:/repo-a/src/a.ts' },
    ];

    apiMock.apiService.checkEmbeddingsCache.mockImplementation((_request: unknown, signal: AbortSignal) => {
      return new Promise((_resolve, reject) => {
        signal.addEventListener(
          'abort',
          () => reject(new Error('aborted')),
          { once: true }
        );
      });
    });

    const context = createMockExtensionContext();
    const participant = new UniversalAIChatParticipant(context);
    const { stream, progressMessages } = createStream();
    let cancelRequested = false;
    let cancelListener: (() => void) | undefined;
    const token = {
      get isCancellationRequested() {
        return cancelRequested;
      },
      onCancellationRequested: (listener: () => void) => {
        cancelListener = listener;
        return { dispose: () => undefined };
      },
    } as unknown as { isCancellationRequested: boolean; onCancellationRequested: (listener: () => void) => { dispose: () => void } };

    const resultPromise = (participant as unknown as { handleChat: Function }).handleChat(
      { prompt: 'Please optimize this prompt' },
      {} as never,
      stream,
      token
    );

    await Promise.resolve();
    cancelRequested = true;
    cancelListener?.();
    await Promise.resolve();

    const result = await resultPromise;

    expect(vscodeState.findFilesCalls).toHaveLength(1);
    expect(apiMock.apiService.checkEmbeddingsCache).not.toHaveBeenCalled();
    expect(progressMessages).toContain('Request cancelled.');
    expect(result).toEqual({ metadata: { command: 'cancelled' } });
  });
});
