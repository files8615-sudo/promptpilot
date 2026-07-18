/**
 * pipeline/GitIntelligence.ts
 * ────────────────────────────
 * Git Repository Branch & Commit Intelligence
 *
 * Runs local git operations to capture branch names, recent commits,
 * changed files, and pull request issue numbers to augment prompt context.
 */
import * as vscode from 'vscode';
import { exec } from 'child_process';


export interface GitInfo {
  branchName?: string;
  recentCommits: string[];
  changedFiles: string[];
  inferredIssueNumber?: string;
}

export class GitIntelligence {
  /**
   * Captures git status of the workspace to infer task goals
   */
  async getGitInfo(): Promise<GitInfo> {
    const folders = vscode.workspace.workspaceFolders;
    if (!folders?.length) {
      return { recentCommits: [], changedFiles: [] };
    }

    const cwd = folders[0].uri.fsPath;

    const branch = await this._runGit('git rev-parse --abbrev-ref HEAD', cwd);
    const commits = await this._runGit('git log -n 5 --oneline', cwd);
    const status = await this._runGit('git diff --name-only', cwd);

    const changedFiles = status ? status.split('\n').filter(f => !!f.trim()) : [];
    const recentCommits = commits ? commits.split('\n').filter(c => !!c.trim()) : [];

    // Infer issue number from branch name (e.g. feature/pp-42-login -> issue #42)
    let inferredIssueNumber: string | undefined;
    if (branch) {
      const match = branch.match(/(?:issue|bug|pp|feat)[-_]?(\d+)/i);
      if (match) {
        inferredIssueNumber = match[1];
      }
    }

    return {
      branchName: branch || undefined,
      recentCommits,
      changedFiles,
      inferredIssueNumber,
    };
  }

  private _runGit(cmd: string, cwd: string): Promise<string> {
    return new Promise((resolve) => {
      exec(cmd, { cwd, timeout: 2000 }, (error, stdout) => {
        if (error) {
          resolve('');
        } else {
          resolve(stdout.trim());
        }
      });
    });
  }
}

/** Singleton */
export const gitIntelligence = new GitIntelligence();
