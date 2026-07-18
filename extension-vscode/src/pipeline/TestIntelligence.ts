/**
 * pipeline/TestIntelligence.ts
 * ─────────────────────────────
 * Test Intelligence — Failing Test Resolver
 *
 * Detects failing tests from terminal output or VS Code test results,
 * resolves the relevant source files (not the whole repo), and assembles
 * a focused "Generate Fix" prompt block. Supports pytest, Jest, Vitest,
 * Go test, Cargo test, and RSpec output formats.
 */
import * as vscode from 'vscode';
import { logStructured } from '../utils/logger';

export interface FailingTest {
  testName: string;
  testFile: string;
  testLine?: number;
  errorMessage: string;
  sourceFiles: string[];   // resolved source files under test
}

export interface TestSnapshot {
  runner: string;
  failingTests: FailingTest[];
  promptBlock: string;
}

// ─── Runner signatures ─────────────────────────────────────────────────────
const RUNNER_PATTERNS: Array<{ name: string; failRx: RegExp; fileRx: RegExp }> = [
  {
    name: 'pytest',
    failRx: /FAILED (.+?)::(.+?) - (.+)/,
    fileRx: /File "(.+?)", line (\d+)/,
  },
  {
    name: 'jest',
    failRx: /● (.+)/,
    fileRx: /at .+? \((.+?):(\d+):\d+\)/,
  },
  {
    name: 'vitest',
    failRx: /✗ (.+)/,
    fileRx: /(.+?\.test\.[tj]s):(\d+)/,
  },
  {
    name: 'go-test',
    failRx: /--- FAIL: (\S+)/,
    fileRx: /(\S+\.go):(\d+)/,
  },
  {
    name: 'cargo',
    failRx: /test (.+?) \.\.\. FAILED/,
    fileRx: /src\/(.+?)\.rs/,
  },
];

export class TestIntelligence {
  /**
   * Parse terminal output and resolve failing tests to source files.
   * @param terminalText  Raw terminal output string (pytest, jest, vitest, etc.)
   */
  async parseFailures(terminalText: string): Promise<TestSnapshot> {
    const lines = terminalText.split('\n');
    let runner = 'unknown';
    const failing: FailingTest[] = [];

    for (const rp of RUNNER_PATTERNS) {
      const matched = lines.some(l => rp.failRx.test(l));
      if (!matched) { continue; }
      runner = rp.name;

      for (let i = 0; i < lines.length; i++) {
        const m = lines[i].match(rp.failRx);
        if (!m) { continue; }

        const testName = (m[2] || m[1] || '').trim();
        const errorMessage = (m[3] || lines[i + 1] || '').trim();

        // Find nearest source file reference
        let testFile = '';
        let testLine: number | undefined;
        for (let j = i + 1; j < Math.min(i + 10, lines.length); j++) {
          const fm = lines[j].match(rp.fileRx);
          if (fm) { testFile = fm[1]; testLine = parseInt(fm[2], 10); break; }
        }

        // Resolve source counterpart (strip test prefix/suffix)
        const sourceFiles = await this._resolveSource(testFile);

        failing.push({ testName, testFile, testLine, errorMessage, sourceFiles });
        if (failing.length >= 5) { break; }  // cap at 5 for prompt budget
      }
      break;
    }

    const promptBlock = this._buildPromptBlock(runner, failing);
    logStructured('info', 'test-intelligence', `${runner}: ${failing.length} failing tests resolved`);
    return { runner, failingTests: failing, promptBlock };
  }

  private async _resolveSource(testFile: string): Promise<string[]> {
    if (!testFile) { return []; }
    // Strip test naming conventions to guess source file
    const base = testFile
      .replace(/test[_-]?/i, '')
      .replace(/[_-]?test\./i, '.')
      .replace(/\.test\./,   '.')
      .replace(/\.spec\./,   '.')
      .replace(/__tests__\//,'src/');

    const candidates: string[] = [];
    if (base !== testFile) {
      // Check if VS Code can find it
      const results = await vscode.workspace.findFiles(`**/${base}`, undefined, 1);
      if (results.length > 0) {
        candidates.push(vscode.workspace.asRelativePath(results[0]));
      }
    }
    return candidates;
  }

  private _buildPromptBlock(runner: string, tests: FailingTest[]): string {
    if (tests.length === 0) { return ''; }
    const lines = [`## Failing Tests (${runner} — auto-captured)`];
    for (const t of tests) {
      lines.push(`\n### ${t.testName}`);
      if (t.testFile) { lines.push(`Test file: ${t.testFile}${t.testLine ? `:${t.testLine}` : ''}`); }
      lines.push(`Error: ${t.errorMessage}`);
      if (t.sourceFiles.length) { lines.push(`Source under test: ${t.sourceFiles.join(', ')}`); }
    }
    return lines.join('\n');
  }
}

export const testIntelligence = new TestIntelligence();
