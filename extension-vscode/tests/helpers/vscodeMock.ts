export type MockCommandCallback = (...args: unknown[]) => unknown;

export interface MockVscodeState {
  isTrusted: boolean;
  workspaceFolders: Array<{ uri: { fsPath: string } }>;
  workspaceFiles: Array<{ fsPath: string }>;
  configuration: Record<string, unknown>;
  asRelativePath: (uri: { fsPath?: string } | string) => string;
  showInputBoxValue: string | undefined;
  activeTextEditor: {
    document: { getText: (selection: unknown) => string };
    selection: unknown;
  } | null;
  registeredCommands: Map<string, MockCommandCallback>;
  executedCommands: Array<{ id: string; args: unknown[] }>;
  registeredCodeLensProviders: Array<{ selector: unknown; provider: unknown }>;
  registeredWebviewProviders: Array<{ viewId: string; provider: unknown }>;
  chatParticipants: Array<MockChatParticipant>;
  statusBarItems: MockStatusBarItem[];
  informationMessages: Array<{ message: string; items: string[] }>;
  warningMessages: Array<{ message: string; items: string[] }>;
  webviewMessageListeners: Array<(message: unknown) => void | Promise<void>>;
  webviewPostedMessages: unknown[];
  configChanges: Array<(event: { affectsConfiguration: (section: string) => boolean }) => void>;
  findFilesCalls: Array<{ include: string; exclude: string; maxResults: number }>;
}

export interface MockChatParticipant {
  id: string;
  iconPath: unknown;
  followupProvider: unknown;
  handler: unknown;
  dispose: () => void;
}

export interface MockStatusBarItem {
  text: string;
  tooltip: string | undefined;
  command: string | undefined;
  show: () => void;
  hide: () => void;
  dispose: () => void;
}

export function createMockVscodeState(): MockVscodeState {
  return {
    isTrusted: true,
    workspaceFolders: [],
    workspaceFiles: [],
    configuration: {},
    asRelativePath: (uri) => {
      if (typeof uri === 'string') {
        return uri;
      }
      return uri.fsPath ?? String(uri);
    },
    showInputBoxValue: undefined,
    activeTextEditor: null,
    registeredCommands: new Map(),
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
  };
}

export function createVscodeMock(state: MockVscodeState): typeof import('vscode') {
  class ThemeIcon {
    constructor(public readonly id: string) {}
  }

  const workspace = {
    get isTrusted(): boolean {
      return state.isTrusted;
    },
    set isTrusted(value: boolean) {
      state.isTrusted = value;
    },
    get workspaceFolders() {
      return state.workspaceFolders;
    },
    getConfiguration: (section: string) => ({
      get: <T>(key: string, defaultValue: T): T => {
        const configKey = `${section}.${key}`;
        return (state.configuration[configKey] as T | undefined) ?? defaultValue;
      },
    }),
    findFiles: async (include: string, exclude: string, maxResults: number) => {
      state.findFilesCalls.push({ include, exclude, maxResults });
      return state.workspaceFiles.map((file) => ({
        fsPath: file.fsPath,
        toString: () => file.fsPath,
      })) as unknown as import('vscode').Uri[];
    },
    asRelativePath: state.asRelativePath,
    onDidChangeConfiguration: (listener: (event: { affectsConfiguration: (section: string) => boolean }) => void) => {
      state.configChanges.push(listener);
      return { dispose: () => undefined };
    },
  };

  const window = {
    get activeTextEditor() {
      return state.activeTextEditor;
    },
    createStatusBarItem: () => {
      const item: MockStatusBarItem = {
        text: '',
        tooltip: undefined,
        command: undefined,
        show: () => undefined,
        hide: () => undefined,
        dispose: () => undefined,
      };
      state.statusBarItems.push(item);
      return item as unknown as import('vscode').StatusBarItem;
    },
    registerWebviewViewProvider: (viewId: string, provider: unknown) => {
      state.registeredWebviewProviders.push({ viewId, provider });
      return { dispose: () => undefined };
    },
    showInformationMessage: async (message: string, ...items: string[]) => {
      state.informationMessages.push({ message, items });
      return items[0];
    },
    showWarningMessage: async (message: string, ...items: string[]) => {
      state.warningMessages.push({ message, items });
      return items[0];
    },
    showInputBox: async () => state.showInputBoxValue,
  };

  const commands = {
    registerCommand: (id: string, callback: MockCommandCallback) => {
      state.registeredCommands.set(id, callback);
      return { dispose: () => state.registeredCommands.delete(id) };
    },
    executeCommand: async (id: string, ...args: unknown[]) => {
      state.executedCommands.push({ id, args });
      return state.registeredCommands.get(id)?.(...args);
    },
  };

  const languages = {
    registerCodeLensProvider: (selector: unknown, provider: unknown) => {
      state.registeredCodeLensProviders.push({ selector, provider });
      return { dispose: () => undefined };
    },
  };

  const chat = {
    createChatParticipant: (id: string, handler: unknown) => {
      const participant: MockChatParticipant = {
        id,
        iconPath: undefined,
        followupProvider: undefined,
        handler,
        dispose: () => undefined,
      };
      state.chatParticipants.push(participant);
      return participant as unknown as import('vscode').ChatParticipant;
    },
  };

  const Uri = {
    file: (fsPath: string) => ({ fsPath, toString: () => fsPath }),
  };

  return {
    workspace,
    window,
    commands,
    languages,
    chat,
    Uri,
    ThemeIcon,
    StatusBarAlignment: { Right: 1 },
  } as unknown as typeof import('vscode');
}

export interface MockExtensionContextOptions {
  overrides?: Partial<import('vscode').ExtensionContext>;
  initialSecrets?: Record<string, string>;
  initialGlobalState?: Record<string, unknown>;
}

export function createMockExtensionContext(options: MockExtensionContextOptions = {}): import('vscode').ExtensionContext {
  const { overrides = {}, initialSecrets = {}, initialGlobalState = {} } = options;
  const secretStore = new Map<string, string>();
  const globalState = new Map<string, unknown>();

  for (const [key, value] of Object.entries(initialSecrets)) {
    secretStore.set(key, value);
  }

  for (const [key, value] of Object.entries(initialGlobalState)) {
    globalState.set(key, value);
  }

  const context = {
    extensionUri: { fsPath: 'c:/extension' },
    subscriptions: [],
    secrets: {
      get: async (key: string) => secretStore.get(key),
      store: async (key: string, value: string) => {
        secretStore.set(key, value);
      },
      delete: async (key: string) => {
        secretStore.delete(key);
      },
    },
    globalState: {
      get: <T>(key: string) => globalState.get(key) as T | undefined,
      update: async (key: string, value: unknown) => {
        globalState.set(key, value);
      },
    },
    ...overrides,
  } as unknown as import('vscode').ExtensionContext;

  return context;
}

export function createMockWebviewView() {
  const listeners: Array<(message: unknown) => void | Promise<void>> = [];
  const webview = {
    cspSource: 'vscode-resource:',
    options: undefined as unknown,
    html: '',
    postMessage: async (message: unknown) => {
      const { webviewPostedMessages } = mockState;
      webviewPostedMessages.push(message);
      return true;
    },
    onDidReceiveMessage: (listener: (message: unknown) => void | Promise<void>) => {
      listeners.push(listener);
      mockState.webviewMessageListeners = listeners;
      return { dispose: () => undefined };
    },
  };

  const mockState = createMockVscodeState();
  return {
    view: {
      webview,
    },
    state: mockState,
    fireMessage: async (message: unknown) => {
      for (const listener of listeners) {
        await listener(message);
      }
    },
  };
}
