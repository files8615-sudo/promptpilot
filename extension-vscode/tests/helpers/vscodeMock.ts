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

  class ThemeColor {
    constructor(public readonly id: string) {}
  }

  class Range {
    constructor(
      public readonly start: { line: number; character: number },
      public readonly end:   { line: number; character: number },
    ) {}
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
    onDidChangeTextDocument: () => ({ dispose: () => undefined }),
    createFileSystemWatcher: () => ({
      onDidCreate: () => ({ dispose: () => undefined }),
      onDidChange: () => ({ dispose: () => undefined }),
      onDidDelete: () => ({ dispose: () => undefined }),
      dispose: () => undefined,
    }),
    openTextDocument: async (uriOrPath: unknown) => ({
      getText: () => '',
      uri: { fsPath: typeof uriOrPath === 'string' ? uriOrPath : (uriOrPath as { fsPath?: string })?.fsPath ?? '' },
    }),
    applyEdit: async () => true,
    readFile: async () => new Uint8Array(),
    fs: {
      readFile: async () => new Uint8Array(),
      writeFile: async () => undefined,
      stat: async () => ({ type: 1, ctime: 0, mtime: 0, size: 0 }),
      readDirectory: async () => [] as Array<[string, number]>,
      createDirectory: async () => undefined,
      delete: async () => undefined,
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
    showErrorMessage: async (message: string, ...items: string[]) => {
      state.warningMessages.push({ message, items });
      return items[0];
    },
    createOutputChannel: () => ({
      appendLine: () => undefined,
      append: () => undefined,
      clear: () => undefined,
      dispose: () => undefined,
      show: () => undefined,
    }),
    createTextEditorDecorationType: () => ({
      dispose: () => undefined,
      key: 'mock-decoration',
    }),
    onDidChangeTextEditorSelection: () => ({ dispose: () => undefined }),
    onDidChangeActiveTextEditor: () => ({ dispose: () => undefined }),
    withProgress: async (_opts: unknown, task: (progress: unknown) => Promise<unknown>) =>
      task({ report: () => undefined }),
    setDecorations: () => undefined,
    createWebviewPanel: () => ({
      webview: { html: '', onDidReceiveMessage: () => ({ dispose: () => undefined }), postMessage: () => undefined, asWebviewUri: (u: unknown) => u },
      onDidDispose: () => ({ dispose: () => undefined }),
      reveal: () => undefined,
      dispose: () => undefined,
    }),
    registerUriHandler: () => ({ dispose: () => undefined }),
    tabGroups: { all: [], onDidChangeTabs: () => ({ dispose: () => undefined }) },
    get activeTerminal() { return undefined; },
    showMessage: async (_type: unknown, message: string, ...items: string[]) => items[0],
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
    getCommands: async () => [] as string[],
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

  const env = {
    isTelemetryEnabled: false,
    onDidChangeTelemetryEnabled: () => ({ dispose: () => undefined }),
  };

  class EventEmitter<T> {
    private _listeners: Array<(e: T) => any> = [];
    get event() {
      return (listener: (e: T) => any) => {
        this._listeners.push(listener);
        return {
          dispose: () => {
            this._listeners = this._listeners.filter((l) => l !== listener);
          },
        };
      };
    }
    fire(data: T) {
      this._listeners.forEach((l) => l(data));
    }
    dispose() {
      this._listeners = [];
    }
  }

  return {
    workspace,
    window,
    commands,
    languages,
    chat,
    Uri,
    ThemeIcon,
    ThemeColor,
    Range,
    StatusBarAlignment: { Right: 1, Left: 2 },
    env,
    EventEmitter,
    // ── Enums required at activation time ──────────────────────────────────
    DecorationRangeBehavior: { OpenOpen: 0, ClosedClosed: 1, OpenClosed: 2, ClosedOpen: 3 },
    DiagnosticSeverity:      { Error: 0, Warning: 1, Information: 2, Hint: 3 },
    ConfigurationTarget:     { Global: 1, Workspace: 2, WorkspaceFolder: 3 },
    ProgressLocation:        { Notification: 15, Window: 10, SourceControl: 1 },
    ViewColumn:              { Active: -1, Beside: -2, One: 1, Two: 2, Three: 3 },
    FileType:                { Unknown: 0, File: 1, Directory: 2, SymbolicLink: 64 },
    Disposable: class {
      constructor(private readonly _fn: () => unknown) {}
      dispose() { this._fn(); }
      static from(...d: Array<{ dispose(): unknown }>) { return new this(() => d.forEach(x => x.dispose())); }
    },
    extensions: {
      getExtension: () => undefined,
      all: [],
      onDidChange: () => ({ dispose: () => undefined }),
    },
    tasks: {
      registerTaskProvider: () => ({ dispose: () => undefined }),
      fetchTasks: async () => [],
      executeTask: async () => undefined,
    },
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
    extensionUri: { fsPath: 'c:/extension', toString: () => 'c:/extension' },
    storageUri:       { fsPath: 'c:/extension/storage',       toString: () => 'c:/extension/storage' },
    globalStorageUri: { fsPath: 'c:/extension/global-storage', toString: () => 'c:/extension/global-storage' },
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
  const visibilityListeners: Array<() => void> = [];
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
      visible: true,
      onDidChangeVisibility: (listener: () => void) => {
        visibilityListeners.push(listener);
        return { dispose: () => undefined };
      },
    },
    state: mockState,
    fireMessage: async (message: unknown) => {
      for (const listener of listeners) {
        await listener(message);
      }
    },
    fireVisibilityChange: () => {
      for (const listener of visibilityListeners) {
        listener();
      }
    },
  };
}
