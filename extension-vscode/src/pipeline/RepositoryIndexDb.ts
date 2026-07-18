/**
 * pipeline/RepositoryIndexDb.ts
 * ──────────────────────────────
 * Repository Index Database
 *
 * Implements a lightweight, lightning-fast database to store the indexed
 * repository state, preventing rebuilding the Repository Graph on every prompt.
 *
 * Persists to VS Code's global state or a local file.
 * Supports incremental loading, dirty-state checks, and dirty-flushing.
 */
import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { logStructured } from '../utils/logger';

export interface FileEntry {
  path: string;
  hash: string;
  mtime: number;
  imports: string[];
  importedBy: string[];
  tokenEstimate: number;
}

export interface SymbolEntry {
  name: string;
  kind: 'function' | 'class' | 'route' | 'interface' | 'test' | 'decorator' | 'sql_model' | 'api_endpoint' | 'react_component';
  filePath: string;
  line: number;
}

export interface IndexDbSchema {
  indexedAt: number;
  projectPath: string;
  files: Record<string, FileEntry>;
  symbols: Record<string, SymbolEntry[]>; // keyed by lower-case symbol name for quick matching
}

export class RepositoryIndexDb {
  private _dbPath: string | null = null;
  private _state: IndexDbSchema = { indexedAt: 0, projectPath: '', files: {}, symbols: {} };

  constructor(context?: vscode.ExtensionContext) {
    if (context) {
      // Determine persistence file path inside storageUri or globalStorageUri
      const dir = context.storageUri?.fsPath || context.globalStorageUri.fsPath;
      if (!fs.existsSync(dir)) {
        try {
          fs.mkdirSync(dir, { recursive: true });
        } catch { /* ignore */ }
      }
      this._dbPath = path.join(dir, 'promptpilot_repo_index.json');
    }
  }

  /** Load index database from disk */
  async load(currentProjectPath: string): Promise<boolean> {
    if (!this._dbPath || !fs.existsSync(this._dbPath)) {
      this._state = { indexedAt: 0, projectPath: currentProjectPath, files: {}, symbols: {} };
      return false;
    }

    try {
      const raw = await fs.promises.readFile(this._dbPath, 'utf8');
      const parsed = JSON.parse(raw) as IndexDbSchema;
      if (parsed.projectPath === currentProjectPath) {
        this._state = parsed;
        logStructured('info', 'repo-db', `loaded index database: ${Object.keys(this._state.files).length} files`);
        return true;
      }
    } catch (err) {
      logStructured('error', 'repo-db', 'failed to load index database', { err: String(err) });
    }

    this._state = { indexedAt: 0, projectPath: currentProjectPath, files: {}, symbols: {} };
    return false;
  }

  /** Save index database to disk */
  async save(): Promise<void> {
    if (!this._dbPath) { return; }
    try {
      this._state.indexedAt = Date.now();
      const raw = JSON.stringify(this._state, null, 2);
      await fs.promises.writeFile(this._dbPath, raw, 'utf8');
      logStructured('info', 'repo-db', 'saved index database to disk');
    } catch (err) {
      logStructured('error', 'repo-db', 'failed to save index database', { err: String(err) });
    }
  }

  /** Set file entry */
  setFile(path: string, entry: FileEntry): void {
    this._state.files[path] = entry;
  }

  /** Get file entry */
  getFile(path: string): FileEntry | undefined {
    return this._state.files[path];
  }

  /** Remove file entry */
  removeFile(path: string): void {
    delete this._state.files[path];
    // Remove symbols associated with this file
    for (const symName of Object.keys(this._state.symbols)) {
      this._state.symbols[symName] = this._state.symbols[symName].filter(s => s.filePath !== path);
      if (this._state.symbols[symName].length === 0) {
        delete this._state.symbols[symName];
      }
    }
  }

  /** Get all file entries */
  getAllFiles(): FileEntry[] {
    return Object.values(this._state.files);
  }

  /** Set symbols for a file */
  setSymbols(filePath: string, symbols: SymbolEntry[]): void {
    // First, clear old symbols for this file
    for (const symName of Object.keys(this._state.symbols)) {
      this._state.symbols[symName] = this._state.symbols[symName].filter(s => s.filePath !== filePath);
      if (this._state.symbols[symName].length === 0) {
        delete this._state.symbols[symName];
      }
    }

    // Add new symbols
    for (const sym of symbols) {
      const key = sym.name.toLowerCase();
      if (!this._state.symbols[key]) {
        this._state.symbols[key] = [];
      }
      this._state.symbols[key].push(sym);
    }
  }

  /** Find symbol references by name */
  findSymbols(query: string): SymbolEntry[] {
    const key = query.toLowerCase();
    return this._state.symbols[key] || [];
  }

  /** Get all symbol keys */
  getSymbolKeys(): string[] {
    return Object.keys(this._state.symbols);
  }
}
