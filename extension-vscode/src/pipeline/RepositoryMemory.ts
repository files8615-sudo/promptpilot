/**
 * pipeline/RepositoryMemory.ts
 * ─────────────────────────────
 * Repository Memory — Persistent Project Knowledge Base
 *
 * Remembers across sessions:
 *   • Architecture style & patterns
 *   • Business rules (extracted from comments / decisions)
 *   • Frequently used modules (heat-map based)
 *   • Naming conventions (inferred from codebase)
 *   • Coding style preferences (tabWidth, quotes, etc.)
 *
 * Unlike PromptMemory (which stores prompt snippets), RepositoryMemory
 * stores structural knowledge that survives window reloads and OS restarts.
 */
import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { logStructured } from '../utils/logger';

export interface RepoMemoryState {
  architecture?: {
    style: string;
    conventions: string[];
    detectedAt: number;
  };
  businessRules: string[];
  frequentModules: Record<string, number>;   // relativePath → access count
  namingConventions: {
    casing?: 'camelCase' | 'PascalCase' | 'snake_case' | 'kebab-case';
    filePattern?: string;
    interfacePrefix?: string;
    testSuffix?: string;
  };
  codingStyle: {
    tabWidth?: number;
    quotes?: 'single' | 'double';
    semicolons?: boolean;
  };
  updatedAt: number;
}

const DEFAULT_STATE: RepoMemoryState = {
  businessRules: [],
  frequentModules: {},
  namingConventions: {},
  codingStyle: {},
  updatedAt: 0,
};

export class RepositoryMemory {
  private _statePath: string | null = null;
  private _state: RepoMemoryState = { ...DEFAULT_STATE };

  /** Must be called at extension activation with a valid context */
  async init(context: vscode.ExtensionContext): Promise<void> {
    const dir = context.storageUri?.fsPath ?? context.globalStorageUri.fsPath;
    if (!fs.existsSync(dir)) {
      try { fs.mkdirSync(dir, { recursive: true }); } catch { /* ok */ }
    }
    this._statePath = path.join(dir, 'promptpilot_repo_memory.json');
    await this._load();
    logStructured('info', 'repo-memory', `loaded ${this._state.businessRules.length} business rules, ${Object.keys(this._state.frequentModules).length} module heat entries`);
  }

  // ── Architecture ──────────────────────────────────────────────────────────

  async rememberArchitecture(style: string, conventions: string[]): Promise<void> {
    this._state.architecture = { style, conventions, detectedAt: Date.now() };
    await this._save();
  }

  getArchitecture(): RepoMemoryState['architecture'] { return this._state.architecture; }

  // ── Business Rules ────────────────────────────────────────────────────────

  async addBusinessRule(rule: string): Promise<void> {
    if (this._state.businessRules.includes(rule)) { return; }
    this._state.businessRules = [...this._state.businessRules.slice(-49), rule]; // keep last 50
    await this._save();
  }

  getBusinessRules(): string[] { return [...this._state.businessRules]; }

  // ── Module Heat Map ───────────────────────────────────────────────────────

  async recordModuleAccess(relativePath: string): Promise<void> {
    this._state.frequentModules[relativePath] =
      (this._state.frequentModules[relativePath] ?? 0) + 1;
    // Periodically prune entries with count ≤ 1 to avoid unbounded growth
    if (Object.keys(this._state.frequentModules).length > 200) {
      this._state.frequentModules = Object.fromEntries(
        Object.entries(this._state.frequentModules).filter(([, v]) => v > 1)
      );
    }
    await this._save();
  }

  getTopModules(topN = 10): Array<{ path: string; accesses: number }> {
    return Object.entries(this._state.frequentModules)
      .sort(([, a], [, b]) => b - a)
      .slice(0, topN)
      .map(([p, accesses]) => ({ path: p, accesses }));
  }

  // ── Naming Conventions ────────────────────────────────────────────────────

  async learnNamingConvention(sample: Partial<RepoMemoryState['namingConventions']>): Promise<void> {
    Object.assign(this._state.namingConventions, sample);
    await this._save();
  }

  getNamingConventions(): RepoMemoryState['namingConventions'] {
    return { ...this._state.namingConventions };
  }

  // ── Coding Style ──────────────────────────────────────────────────────────

  async learnCodingStyle(sample: Partial<RepoMemoryState['codingStyle']>): Promise<void> {
    Object.assign(this._state.codingStyle, sample);
    await this._save();
  }

  getCodingStyle(): RepoMemoryState['codingStyle'] { return { ...this._state.codingStyle }; }

  // ── Prompt Block ──────────────────────────────────────────────────────────

  buildPromptBlock(): string {
    const lines: string[] = ['## Repository Memory (PromptPilot Persistent Knowledge)'];
    if (this._state.architecture) {
      lines.push(`**Architecture**: ${this._state.architecture.style}`);
      this._state.architecture.conventions.forEach(c => lines.push(`  • ${c}`));
    }
    if (this._state.businessRules.length) {
      lines.push('\n**Business Rules**:');
      this._state.businessRules.slice(-5).forEach(r => lines.push(`  • ${r}`));
    }
    const topMods = this.getTopModules(5);
    if (topMods.length) {
      lines.push('\n**Frequently Used Modules**: ' + topMods.map(m => m.path).join(', '));
    }
    const style = this._state.codingStyle;
    if (Object.keys(style).length) {
      const styleStr = [
        style.tabWidth ? `${style.tabWidth}-space indent` : '',
        style.quotes   ? `${style.quotes} quotes` : '',
        style.semicolons !== undefined ? (style.semicolons ? 'semicolons' : 'no semicolons') : '',
      ].filter(Boolean).join(', ');
      if (styleStr) { lines.push(`**Coding Style**: ${styleStr}`); }
    }
    return lines.join('\n');
  }

  // ── Persistence ───────────────────────────────────────────────────────────

  private async _load(): Promise<void> {
    if (!this._statePath || !fs.existsSync(this._statePath)) { return; }
    try {
      const raw = await fs.promises.readFile(this._statePath, 'utf8');
      this._state = { ...DEFAULT_STATE, ...(JSON.parse(raw) as Partial<RepoMemoryState>) };
    } catch { /* corrupt — reset */ }
  }

  private async _save(): Promise<void> {
    if (!this._statePath) { return; }
    this._state.updatedAt = Date.now();
    try {
      await fs.promises.writeFile(this._statePath, JSON.stringify(this._state, null, 2), 'utf8');
    } catch (err) {
      logStructured('error', 'repo-memory', 'save failed', { err: String(err) });
    }
  }
}

export const repositoryMemory = new RepositoryMemory();
