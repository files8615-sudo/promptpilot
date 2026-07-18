/**
 * pipeline/KnowledgeEngine.ts
 * ───────────────────────────
 * Repository Guidelines & Architectural Blueprint Engine
 *
 * Injects codebase architectural blueprints, style guides, and local README rules
 * as system prompts to align LLM responses with project conventions.
 */
import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';

export class KnowledgeEngine {
  /**
   * Scans root workspace directories for documentation files and returns
   * guidelines to append to the system prompt instructions.
   */
  async getGuidelines(): Promise<string> {
    const folders = vscode.workspace.workspaceFolders;
    if (!folders?.length) { return ''; }

    const rootDir = folders[0].uri.fsPath;
    const candidates = [
      path.join(rootDir, 'README.md'),
      path.join(rootDir, 'docs', 'architecture.md'),
      path.join(rootDir, '.github', 'CONTRIBUTING.md'),
      path.join(rootDir, 'CONTRIBUTING.md'),
    ];

    const rules: string[] = [];

    for (const file of candidates) {
      if (fs.existsSync(file)) {
        try {
          const content = await fs.promises.readFile(file, 'utf8');
          // Extract headers or lines containing "conventions", "rules", "architecture"
          const lines = content.split('\n');
          for (const line of lines) {
            const trimmed = line.trim();
            if (trimmed.startsWith('- ') && (
              trimmed.includes('use ') ||
              trimmed.includes('prefer ') ||
              trimmed.includes('convention') ||
              trimmed.includes('always ')
            )) {
              rules.push(trimmed.slice(2));
            }
          }
        } catch { /* ignore */ }
      }
    }

    if (rules.length === 0) {
      return '';
    }

    return '\n## Architectural Guidelines & Conventions:\n' +
      rules.slice(0, 10).map((r, i) => `${i + 1}. ${r}`).join('\n') + '\n';
  }
}

/** Singleton */
export const knowledgeEngine = new KnowledgeEngine();
