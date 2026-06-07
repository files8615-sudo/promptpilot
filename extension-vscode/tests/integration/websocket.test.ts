import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import WebSocket, { WebSocketServer } from 'ws';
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

vi.mock('vscode', () => createVscodeMock(vscodeState as never));

import { eventClient } from '../../src/eventClient';

let server: WebSocketServer | undefined;
let originalWebSocket: unknown;

async function createServer(): Promise<WebSocketServer> {
  return await new Promise<WebSocketServer>((resolve, reject) => {
    const instance = new WebSocketServer({ port: 0 });
    instance.once('listening', () => resolve(instance));
    instance.once('error', reject);
  });
}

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

describe('eventClient websocket integration', () => {
  beforeEach(() => {
    resetState();
    vi.useFakeTimers();
    vi.spyOn(Math, 'random').mockReturnValue(0);
    originalWebSocket = (globalThis as { WebSocket?: unknown }).WebSocket;
    (globalThis as { WebSocket?: unknown }).WebSocket = WebSocket as unknown;
  });

  afterEach(async () => {
    eventClient.disconnect();
    if (server) {
      await new Promise<void>((resolve) => server?.close(() => resolve()));
      server = undefined;
    }
    if (originalWebSocket === undefined) {
      delete (globalThis as { WebSocket?: unknown }).WebSocket;
    } else {
      (globalThis as { WebSocket?: unknown }).WebSocket = originalWebSocket;
    }
    vi.useRealTimers();
  });

  it('reconnects with cursor replay and ignores malformed frames', async () => {
    server = await createServer();
    const port = (server.address() as { port: number }).port;
    const seenRequests: string[] = [];
    const receivedEvents: Array<{ type: string; event_id?: string }> = [];
    let firstConnectionResolve!: () => void;
    let secondConnectionResolve!: () => void;
    let firstEventResolve!: () => void;
    let secondEventResolve!: () => void;
    const firstConnection = new Promise<void>((resolve) => {
      firstConnectionResolve = resolve;
    });
    const secondConnection = new Promise<void>((resolve) => {
      secondConnectionResolve = resolve;
    });
    const firstEvent = new Promise<void>((resolve) => {
      firstEventResolve = resolve;
    });
    const secondEvent = new Promise<void>((resolve) => {
      secondEventResolve = resolve;
    });

    server.on('connection', (socket, request) => {
      seenRequests.push(request.url ?? '');
      if (seenRequests.length === 1) {
        firstConnectionResolve();
        socket.send('this is not json');
        socket.send(JSON.stringify({ type: 'roi.updated', event_id: '1-0', payload: { cost_saved_usd: 1 } }));
        socket.close(4002, 'retry');
        return;
      }

      secondConnectionResolve();
      socket.send(JSON.stringify({ type: 'roi.updated', event_id: '2-0', payload: { cost_saved_usd: 2 } }));
      socket.send(JSON.stringify({ type: 'heartbeat' }));
    });

    const context = createMockExtensionContext();
    eventClient.setContext(context);
    eventClient.on('roi.updated', (event) => {
      receivedEvents.push({ type: event.type, event_id: event.event_id });
      if (receivedEvents.length === 1) {
        firstEventResolve();
      }
      if (receivedEvents.length === 2) {
        secondEventResolve();
      }
    });

    await eventClient.connect(`http://127.0.0.1:${port}`, async () => 'token-123');
    await firstConnection;
    await firstEvent;
    await vi.advanceTimersByTimeAsync(0);
    expect(seenRequests[0]).toContain('last_event_id=0-0');
    expect(receivedEvents).toEqual([{ type: 'roi.updated', event_id: '1-0' }]);

    await eventClient.reconnect();
    await secondConnection;
    await secondEvent;
    await vi.advanceTimersByTimeAsync(0);

    expect(seenRequests[1]).toContain('last_event_id=1-0');
    expect(receivedEvents).toEqual([
      { type: 'roi.updated', event_id: '1-0' },
      { type: 'roi.updated', event_id: '2-0' },
    ]);
    expect(eventClient.lastEventId).toBe('2-0');
  });
});
