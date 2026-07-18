/**
 * services/ContextLockManager.ts
 * ────────────────────────────────
 * Initiative 5 — AI Context Lock
 *
 * Lets developers restrict AI access to specific modules.
 * "I'm working on auth — keep AI away from payment code."
 *
 * UX:
 *   Right-click folder → "Lock to this context" → .promptpilot/context-lock.json written
 *   Right-click file   → "Exclude from AI context"
 *   Command palette    → "PromptPilot: Clear Context Lock"
 *
 * ContextEngine reads the lock before building ContextPlan.
 * PolicyEngine already has RESTRICTED_DIRECTORY_ACCESSED — this
 * adds another enforcement layer above it.
 *
 * Lock file location: <workspace>/.promptpilot/context-lock.json
 *
 * Security: files in `exclude` are NEVER included in context plan,
 * regardless of relevance score. Payment and credential directories
 * should be locked out permanently.
 */
import * as vscode from 'vscode';
import * as path   from 'path';
import { logStructured } from '../utils/logger';

export interface ContextLock {
  include:  string[];      // always include these paths (glob-ish prefix match)
  exclude:  string[];      // never include these paths
  reason?:  string;        // optional label ("Auth sprint — week 2026-07-14")
  setAt:    number;        // timestamp
}

const LOCK_DIR  = '.promptpilot';
const LOCK_FILE = 'context-lock.json';
const EMPTY_LOCK: ContextLock = { include: [], exclude: [], setAt: 0 };

export class ContextLockManager {
  private _lock: ContextLock | null = null;
  private _lockUri: vscode.Uri | null = null;
  private _watcher: vscode.FileSystemWatcher | null = null;

  // ── Lifecycle ──────────────────────────────────────────────────────────────

  activate(context: vscode.ExtensionContext): void {
    this._resolveUri();
    void this._load();

    // Watch for external edits to the lock file
    if (this._lockUri) {
      this._watcher = vscode.workspace.createFileSystemWatcher(
        new vscode.RelativePattern(
          vscode.workspace.workspaceFolders?.[0] ?? vscode.Uri.file(''),
          `${LOCK_DIR}/${LOCK_FILE}`,
        )
      );
      this._watcher.onDidChange(() => void this._load());
      this._watcher.onDidCreate(() => void this._load());
      this._watcher.onDidDelete(() => { this._lock = null; });
      context.subscriptions.push(this._watcher);
    }

    // Register VS Code commands for right-click UX
    context.subscriptions.push(
      vscode.commands.registerCommand(
        'universal-ai.lockToContext',
        (uri: vscode.Uri) => this._lockToContext(uri),
      ),
      vscode.commands.registerCommand(
        'universal-ai.excludeFromContext',
        (uri: vscode.Uri) => this._excludeFromContext(uri),
      ),
      vscode.commands.registerCommand(
        'universal-ai.clearContextLock',
        () => this._clearLock(),
      ),
      vscode.commands.registerCommand(
        'universal-ai.viewContextLock',
        () => this._viewLock(),
      ),
    );

    logStructured('info', 'context-lock', 'activated');
  }

  dispose(): void {
    this._watcher?.dispose();
  }

  // ── Public API (used by ContextEngine) ────────────────────────────────────

  /** Returns the active lock, or null if no lock is set. */
  getLock(): ContextLock | null {
    return this._lock && (this._lock.include.length > 0 || this._lock.exclude.length > 0)
      ? this._lock
      : null;
  }

  /** Returns true if a file path should be EXCLUDED from context. */
  isExcluded(filePath: string): boolean {
    const lock = this.getLock();
    if (!lock || lock.exclude.length === 0) { return false; }
    return lock.exclude.some((ex) => this._matchesPrefix(filePath, ex));
  }

  /** Returns true if a file path is explicitly LOCKED IN to context. */
  isLocked(filePath: string): boolean {
    const lock = this.getLock();
    if (!lock || lock.include.length === 0) { return false; }
    return lock.include.some((inc) => this._matchesPrefix(filePath, inc));
  }

  /** Returns lock status badge for Context Inspector UI. */
  getLockStatus(filePath: string): 'locked' | 'excluded' | 'free' {
    if (this.isExcluded(filePath)) { return 'excluded'; }
    if (this.isLocked(filePath))   { return 'locked'; }
    return 'free';
  }

  // ── Command handlers ──────────────────────────────────────────────────────

  private async _lockToContext(uri: vscode.Uri): Promise<void> {
    const rel = this._toRelative(uri);
    if (!rel) { return; }

    const current = this._lock ?? { ...EMPTY_LOCK };
    if (!current.include.includes(rel)) {
      current.include.push(rel);
    }
    current.setAt = Date.now();

    const reason = await vscode.window.showInputBox({
      prompt: 'Optional: describe this context lock (e.g. "Auth sprint")',
      placeHolder: 'Context lock reason',
      ignoreFocusOut: false,
    });
    if (reason) { current.reason = reason; }

    await this._save(current);
    void vscode.window.showInformationMessage(
      `✦ PromptPilot: AI context locked to ${rel}. Only this module's files will be analyzed.`,
    );
    logStructured('info', 'context-lock', 'locked', { rel });
  }

  private async _excludeFromContext(uri: vscode.Uri): Promise<void> {
    const rel = this._toRelative(uri);
    if (!rel) { return; }

    const current = this._lock ?? { ...EMPTY_LOCK };
    if (!current.exclude.includes(rel)) {
      current.exclude.push(rel);
    }
    current.setAt = Date.now();
    await this._save(current);

    void vscode.window.showInformationMessage(
      `✦ PromptPilot: ${rel} excluded from AI context. AI will never access this path.`,
    );
    logStructured('info', 'context-lock', 'excluded', { rel });
  }

  private async _clearLock(): Promise<void> {
    this._lock = null;
    if (this._lockUri) {
      try {
        await vscode.workspace.fs.delete(this._lockUri);
      } catch {
        // File may not exist — that's fine
      }
    }
    void vscode.window.showInformationMessage('✦ PromptPilot: Context lock cleared. All files accessible to AI.');
    logStructured('info', 'context-lock', 'cleared');
  }

  private _viewLock(): void {
    const lock = this.getLock();
    if (!lock) {
      void vscode.window.showInformationMessage('PromptPilot: No context lock active. All files accessible to AI.');
      return;
    }
    const lines = [
      `Context Lock${lock.reason ? ` — ${lock.reason}` : ''}`,
      `Set: ${new Date(lock.setAt).toLocaleString()}`,
      '',
      lock.include.length > 0 ? `Locked in (${lock.include.length}):\n${lock.include.map((p) => `  ✓ ${p}`).join('\n')}` : '',
      lock.exclude.length > 0 ? `Excluded (${lock.exclude.length}):\n${lock.exclude.map((p) => `  ✗ ${p}`).join('\n')}` : '',
    ].filter(Boolean).join('\n');

    const channel = vscode.window.createOutputChannel('PromptPilot — Context Lock');
    channel.clear();
    channel.appendLine(lines);
    channel.show();
  }

  // ── Private helpers ───────────────────────────────────────────────────────

  private _resolveUri(): void {
    const root = vscode.workspace.workspaceFolders?.[0]?.uri;
    if (!root) { return; }
    this._lockUri = vscode.Uri.joinPath(root, LOCK_DIR, LOCK_FILE);
  }

  private async _load(): Promise<void> {
    if (!this._lockUri) { return; }
    try {
      const bytes = await vscode.workspace.fs.readFile(this._lockUri);
      const text  = Buffer.from(bytes).toString('utf8');
      this._lock  = JSON.parse(text) as ContextLock;
      logStructured('info', 'context-lock', 'loaded', {
        include: this._lock.include.length,
        exclude: this._lock.exclude.length,
      });
    } catch {
      // No lock file — that's the default state
      this._lock = null;
    }
  }

  private async _save(lock: ContextLock): Promise<void> {
    if (!this._lockUri) { return; }
    const root = vscode.workspace.workspaceFolders?.[0]?.uri;
    if (!root) { return; }

    // Ensure .promptpilot/ directory exists
    const dir = vscode.Uri.joinPath(root, LOCK_DIR);
    try { await vscode.workspace.fs.createDirectory(dir); } catch { /* exists */ }

    const bytes = Buffer.from(JSON.stringify(lock, null, 2), 'utf8');
    await vscode.workspace.fs.writeFile(this._lockUri, bytes);
    this._lock = lock;
  }

  private _toRelative(uri: vscode.Uri): string | null {
    const root = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
    if (!root) { return null; }
    const rel = path.relative(root, uri.fsPath).replace(/\\/g, '/');
    return rel || null;
  }

  private _matchesPrefix(filePath: string, prefix: string): boolean {
    const norm = filePath.replace(/\\/g, '/');
    const pre  = prefix.replace(/\\/g, '/').replace(/\/$/, '');
    return norm === pre || norm.startsWith(pre + '/');
  }
}

/** Singleton — one lock per VS Code window. */
export const contextLockManager = new ContextLockManager();
