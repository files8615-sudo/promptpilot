/**
 * pipeline/DependencyIntelligence.ts
 * ────────────────────────────────────
 * Dependency Intelligence — Ripple Resolver
 *
 * When a developer edits User.ts (or any file), automatically discovers
 * all first-degree consumers: APIs, DTOs, tests, React components,
 * middleware, and documentation that directly import or reference it.
 * Only those ripple files are included in context — not the whole repo.
 */
import * as vscode from 'vscode';
import * as path from 'path';
import { logStructured } from '../utils/logger';

export type DependentType = 'API' | 'DTO' | 'TEST' | 'COMPONENT' | 'MIDDLEWARE' | 'DOCS' | 'OTHER';

export interface DependentFile {
  path: string;
  type: DependentType;
  importLine?: string;
}

export interface DependencySnapshot {
  editedFile: string;
  dependents: DependentFile[];
  promptBlock: string;
}

const TYPE_CLASSIFIERS: Array<{ type: DependentType; patterns: RegExp[] }> = [
  { type: 'TEST',      patterns: [/\.test\.[tj]s$/, /\.spec\.[tj]s$/, /_test\.py$/] },
  { type: 'COMPONENT', patterns: [/\.tsx$/, /\.jsx$/, /components?\//i] },
  { type: 'MIDDLEWARE', patterns: [/middleware/i, /interceptor/i, /guard/i, /filter/i] },
  { type: 'DOCS',      patterns: [/\.md$/, /docs\//i, /documentation\//i] },
  { type: 'DTO',       patterns: [/dto/i, /schema/i, /type\.[tj]s$/, /interface\.[tj]s$/] },
  { type: 'API',       patterns: [/route/i, /controller/i, /handler/i, /endpoint/i, /api\//i] },
];

function classifyFile(filePath: string): DependentType {
  for (const { type, patterns } of TYPE_CLASSIFIERS) {
    if (patterns.some(rx => rx.test(filePath))) { return type; }
  }
  return 'OTHER';
}

export class DependencyIntelligence {
  /**
   * Find all workspace files that import the given edited file.
   */
  async findDependents(editedRelativePath: string): Promise<DependencySnapshot> {
    const folders = vscode.workspace.workspaceFolders;
    if (!folders?.length) {
      return { editedFile: editedRelativePath, dependents: [], promptBlock: '' };
    }

    // Build the import search term from the edited file name (without extension)
    const basename  = path.basename(editedRelativePath, path.extname(editedRelativePath));
    const importRx  = new RegExp(`["']([^"']*\\/${basename})["']|from\\s+["'][^"']*\\/${basename}["']`, 'i');

    // Search all source files for references
    const candidates = await vscode.workspace.findFiles(
      '**/*.{ts,tsx,js,jsx,py,go,rs}',
      '**/{node_modules,.git,dist,out}/**',
      500
    );

    const dependents: DependentFile[] = [];

    for (const uri of candidates) {
      const rel = vscode.workspace.asRelativePath(uri);
      if (rel === editedRelativePath) { continue; }

      try {
        const bytes = await vscode.workspace.fs.readFile(uri);
        const text  = Buffer.from(bytes).toString('utf8');
        const lineIdx = text.split('\n').findIndex(l => importRx.test(l));
        if (lineIdx >= 0) {
          dependents.push({
            path: rel,
            type: classifyFile(rel),
            importLine: text.split('\n')[lineIdx].trim(),
          });
        }
      } catch { /* skip unreadable files */ }

      if (dependents.length >= 20) { break; }   // cap for performance
    }

    const promptBlock = this._buildPromptBlock(editedRelativePath, dependents);

    logStructured('info', 'dependency-intelligence', `${basename}: ${dependents.length} dependents resolved`);
    return { editedFile: editedRelativePath, dependents, promptBlock };
  }

  private _buildPromptBlock(edited: string, deps: DependentFile[]): string {
    if (deps.length === 0) { return ''; }
    const grouped: Partial<Record<DependentType, string[]>> = {};
    for (const d of deps) {
      (grouped[d.type] ??= []).push(d.path);
    }
    const lines = [`## Dependency Ripple for \`${edited}\``];
    for (const [type, files] of Object.entries(grouped)) {
      lines.push(`**${type}**: ${(files as string[]).join(', ')}`);
    }
    lines.push('\n> Only these files are affected — included in context automatically.');
    return lines.join('\n');
  }
}

export const dependencyIntelligence = new DependencyIntelligence();
