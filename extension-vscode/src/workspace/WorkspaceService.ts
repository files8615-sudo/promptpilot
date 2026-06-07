/**
 * workspace/WorkspaceService.ts
 * ──────────────────────────────
 * Encapsulates all workspace file system interactions:
 *  - File enumeration with trust gating
 *  - Sensitive file filtering via SecurityGuard
 *  - Relevance-scored file ranking
 *
 * Injected into panel providers and commands — never calls VS Code APIs
 * from multiple scattered sites.
 */
import * as vscode from 'vscode';
import { securityGuard } from '../security/SecurityGuard';
import { logStructured } from '../utils/logger';
import type { WorkspaceFile } from '../store';

export interface FileEnumerationResult {
  files: WorkspaceFile[];
  /** Number of sensitive files silently dropped */
  blockedCount: number;
  /** True when workspace is untrusted and no files were enumerated */
  trustedRequired: boolean;
}

export class WorkspaceService {
  private static readonly MAX_FILES = 1000;
  private static readonly EXCLUDE    = '**/{node_modules,.git,dist,out,coverage}/**';

  // ── Public API ─────────────────────────────────────────────────────────────

  /** True when the workspace is trusted (or trust API unavailable). */
  isTrusted(): boolean {
    if (typeof vscode.workspace.isTrusted !== 'boolean') { return true; }
    return vscode.workspace.isTrusted;
  }

  /**
   * Enumerate workspace files, filtering out sensitive paths.
   * Safe to call from any context — never throws.
   */
  async enumerateFiles(signal?: AbortSignal): Promise<FileEnumerationResult> {
    if (!this.isTrusted()) {
      return { files: [], blockedCount: 0, trustedRequired: true };
    }

    const folders = vscode.workspace.workspaceFolders ?? [];
    if (folders.length === 0) {
      return { files: [], blockedCount: 0, trustedRequired: false };
    }

    try {
      const uris = await vscode.workspace.findFiles(
        '**/*',
        WorkspaceService.EXCLUDE,
        WorkspaceService.MAX_FILES,
      );

      if (signal?.aborted) {
        return { files: [], blockedCount: 0, trustedRequired: false };
      }

      const allowed: WorkspaceFile[] = [];
      let blockedCount = 0;

      for (const uri of uris) {
        const relativePath = vscode.workspace.asRelativePath(uri);
        if (securityGuard.isFileSensitive(relativePath)) {
          blockedCount++;
          continue;
        }
        allowed.push({ path: relativePath, name: relativePath, relevanceScore: 0, selected: false });
      }

      allowed.sort((a, b) => a.path.localeCompare(b.path));

      if (blockedCount > 0) {
        logStructured('info', 'workspace', `blocked ${blockedCount} sensitive file(s) from picker`);
      }

      return { files: allowed, blockedCount, trustedRequired: false };
    } catch (err) {
      logStructured('error', 'workspace', 'file enumeration failed', { error: String(err) });
      return { files: [], blockedCount: 0, trustedRequired: false };
    }
  }

  /**
   * Read the content of a single trusted workspace file.
   * Returns undefined if the file is outside the workspace root or is sensitive.
   */
  async readFile(relativePath: string): Promise<string | undefined> {
    if (!this.isTrusted()) { return undefined; }
    if (securityGuard.isFileSensitive(relativePath)) { return undefined; }

    const folders = vscode.workspace.workspaceFolders;
    if (!folders?.length) { return undefined; }

    const uri = vscode.Uri.joinPath(folders[0].uri, relativePath);
    // Path traversal check — resolved path must be inside workspace root
    const workspaceRoot = folders[0].uri.fsPath;
    if (!uri.fsPath.startsWith(workspaceRoot)) { return undefined; }

    try {
      const bytes = await vscode.workspace.fs.readFile(uri);
      return Buffer.from(bytes).toString('utf8');
    } catch {
      return undefined;
    }
  }

  /** Returns relative paths of files found matching a glob pattern. */
  async findFiles(include: string, maxResults = 50): Promise<string[]> {
    if (!this.isTrusted()) { return []; }
    try {
      const uris = await vscode.workspace.findFiles(include, WorkspaceService.EXCLUDE, maxResults);
      return uris
        .map((u) => vscode.workspace.asRelativePath(u))
        .filter((p) => !securityGuard.isFileSensitive(p));
    } catch {
      return [];
    }
  }
}

/** Singleton instance — shared across the extension. */
export const workspaceService = new WorkspaceService();
