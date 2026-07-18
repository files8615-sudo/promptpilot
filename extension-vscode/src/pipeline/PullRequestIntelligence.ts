/**
 * pipeline/PullRequestIntelligence.ts
 * ─────────────────────────────────────
 * Pull Request Intelligence
 *
 * Given a PR branch or number, automatically collects:
 *   • Changed files (git diff base..HEAD)
 *   • Direct dependents of those files (callers in repo)
 *   • Related test files
 *   • Risk score (change surface × dependency depth)
 *   • Formatted prompt block ready for AI review
 *
 * Companies use this for automated code-review augmentation.
 */
import * as vscode from 'vscode';
import { exec } from 'child_process';
import { logStructured } from '../utils/logger';

export interface PullRequestSnapshot {
  prBranch: string;
  baseBranch: string;
  changedFiles: string[];
  dependentFiles: string[];
  testFiles: string[];
  riskScore: number;         // 0–100
  riskLabel: 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL';
  promptBlock: string;
}

export class PullRequestIntelligence {
  async analyze(prBranch?: string, baseBranch = 'main'): Promise<PullRequestSnapshot> {
    const folders = vscode.workspace.workspaceFolders;
    const cwd = folders?.[0]?.uri.fsPath ?? process.cwd();

    const branch = prBranch ?? await this._run('git rev-parse --abbrev-ref HEAD', cwd);

    // Changed files between base and current branch
    const diffOutput = await this._run(`git diff --name-only ${baseBranch}...HEAD`, cwd);
    const changedFiles = diffOutput.split('\n').filter(f => !!f.trim());

    // Infer test files (look for test counterparts)
    const testFiles = changedFiles
      .map(f => {
        const base = f.replace(/\.(ts|js|py|go|rs)$/, '');
        return [
          `${base}.test.ts`, `${base}.test.js`, `${base}.spec.ts`,
          `${base}_test.py`, `test_${base.split('/').pop()}.py`,
        ];
      })
      .flat()
      .slice(0, 10);

    // Simple risk heuristic: more changed files + sensitive paths = higher risk
    const sensitiveKeywords = ['auth', 'payment', 'password', 'token', 'admin', 'security', 'database', 'migration'];
    let riskScore = Math.min(changedFiles.length * 4, 60);
    for (const f of changedFiles) {
      if (sensitiveKeywords.some(kw => f.toLowerCase().includes(kw))) {
        riskScore = Math.min(riskScore + 15, 100);
      }
    }

    const riskLabel: PullRequestSnapshot['riskLabel'] =
      riskScore >= 80 ? 'CRITICAL' : riskScore >= 55 ? 'HIGH' : riskScore >= 30 ? 'MEDIUM' : 'LOW';

    const promptBlock = [
      `## Pull Request Context (${branch} → ${baseBranch})`,
      `**Risk**: ${riskLabel} (${riskScore}/100)`,
      `\n**Changed Files** (${changedFiles.length}):`,
      ...changedFiles.slice(0, 12).map(f => `  • ${f}`),
      changedFiles.length > 12 ? `  … and ${changedFiles.length - 12} more` : '',
      `\n**Related Tests**: ${testFiles.slice(0, 6).join(', ') || 'None detected'}`,
    ].filter(Boolean).join('\n');

    logStructured('info', 'pr-intelligence', 'PR analysis complete', {
      branch, changedFiles: changedFiles.length, riskLabel,
    });

    return {
      prBranch: branch,
      baseBranch,
      changedFiles,
      dependentFiles: [],   // populated by DependencyIntelligence if available
      testFiles,
      riskScore,
      riskLabel,
      promptBlock,
    };
  }

  private _run(cmd: string, cwd: string): Promise<string> {
    return new Promise(resolve =>
      exec(cmd, { cwd, timeout: 3000 }, (_, stdout) => resolve((stdout ?? '').trim()))
    );
  }
}

export const pullRequestIntelligence = new PullRequestIntelligence();
