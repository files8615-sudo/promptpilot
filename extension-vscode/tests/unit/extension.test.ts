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
  setAuthTokenProvider: vi.fn(),
  apiService: {
    setBaseUrl: vi.fn(),
  },
}));
const eventClientMock = vi.hoisted(() => ({
  eventClient: {
    setContext: vi.fn(),
    on: vi.fn(),
    onAny: vi.fn(() => () => undefined),   // returns a dispose fn
    clearHandlers: vi.fn(),
    connect: vi.fn().mockResolvedValue(undefined),
    reconnect: vi.fn().mockResolvedValue(undefined),
    disconnect: vi.fn(),
  },
}));

vi.mock('vscode', () => createVscodeMock(vscodeState as never));
vi.mock('../../src/api', () => apiMock);
vi.mock('../../src/eventClient', () => eventClientMock);

import { activate, deactivate } from '../../src/extension';
import { useStore } from '../../src/store';

const ACCESS_TOKEN_SECRET_KEY = 'universal-ai.access-token';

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
    executedCommands: [],
    registeredCodeLensProviders: [],
    registeredWebviewProviders: [],
    chatParticipants: [],
    statusBarItems: [],
    informationMessages: [],
    warningMessages: [],
    webviewMessageListeners: [],
    webviewPostedMessages: [],
    configChanges: [],
    findFilesCalls: [],
  });
  useStore.getState().reset();
  vi.clearAllMocks();
}

describe('extension activation', () => {
  beforeEach(() => {
    resetState();
    // Re-apply after global mockReset (vitest.config mockReset:true strips implementations)
    eventClientMock.eventClient.connect.mockResolvedValue(undefined);
    eventClientMock.eventClient.reconnect.mockResolvedValue(undefined);
    eventClientMock.eventClient.onAny.mockReturnValue(() => undefined);
  });

  it('restores a stored token from SecretStorage on activate', async () => {
    const context = createMockExtensionContext({
      initialSecrets: {
        [ACCESS_TOKEN_SECRET_KEY]: 'stored-token',
      },
    });

    await activate(context);

    expect(useStore.getState().jwtToken).toBe('stored-token');
    expect(apiMock.setAuthTokenProvider).toHaveBeenCalledTimes(1);
    expect(apiMock.apiService.setBaseUrl).toHaveBeenCalledWith('http://127.0.0.1:8000');
    expect(eventClientMock.eventClient.setContext).toHaveBeenCalledWith(context);
    expect(eventClientMock.eventClient.connect).toHaveBeenCalledWith('http://127.0.0.1:8000', expect.any(Function));
  });

  it('registers commands and routes openPanel to the sidebar view', async () => {
    const context = createMockExtensionContext();

    await activate(context);

    expect(Array.from(vscodeState.registeredCommands.keys())).toEqual(
      expect.arrayContaining([
        'universal-ai.openPanel',
        'universal-ai.openSettings',
        'universal-ai.signInWithToken',
        'universal-ai.signOut',
        'universal-ai.optimizeSelection',
      ])
    );

    await vscodeState.registeredCommands.get('universal-ai.openPanel')?.();

    expect(vscodeState.executedCommands).toContainEqual({
      id: 'workbench.view.extension.universal-ai-sidebar',
      args: [],
    });
  });

  it('signs out by clearing SecretStorage, memory, and the event client', async () => {
    const context = createMockExtensionContext({
      initialSecrets: {
        [ACCESS_TOKEN_SECRET_KEY]: 'stored-token',
      },
    });

    await activate(context);
    await vscodeState.registeredCommands.get('universal-ai.signOut')?.();

    expect(await context.secrets.get(ACCESS_TOKEN_SECRET_KEY)).toBeUndefined();
    expect(useStore.getState().jwtToken).toBeNull();
    expect(eventClientMock.eventClient.disconnect).toHaveBeenCalledTimes(1);
    expect(vscodeState.informationMessages).toContainEqual({
      message: 'Universal AI token cleared from OS credential manager and memory.',
      items: [],
    });
  });

  it('clears in-memory credentials on deactivate', async () => {
    const context = createMockExtensionContext({
      initialSecrets: {
        [ACCESS_TOKEN_SECRET_KEY]: 'stored-token',
      },
    });

    await activate(context);
    useStore.getState().setJwtToken('ephemeral-token');

    await deactivate();

    expect(useStore.getState().jwtToken).toBeNull();
    expect(useStore.getState().currentAnalysis).toBeNull();
    expect(eventClientMock.eventClient.disconnect).toHaveBeenCalled();
  });
});
