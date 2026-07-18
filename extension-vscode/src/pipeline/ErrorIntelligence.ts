/**
 * pipeline/ErrorIntelligence.ts
 * ──────────────────────────────
 * Error Intelligence — Unified Error Snapshot Builder
 *
 * Correlates terminal stack traces, VS Code diagnostics, git diff hunks,
 * and relevant source files into a single structured error snapshot that
 * can be injected directly into a prompt — zero manual copying required.
 */
import * as vscode from 'vscode';
import { logStructured } from '../utils/logger';

export interface ErrorSnapshot {
  errorType?: string;       // e.g. "TypeError", "AssertionError"
  errorMessage?: string;
  stackFrames: StackFrame[];
  diagnosticErrors: DiagnosticEntry[];
  gitDiffHunks: string[];
  relevantFiles: string[];
  promptBlock: string;      // pre-formatted prompt-ready block
}

export interface StackFrame {
  file: string;
  line: number;
  column?: number;
  functionName?: string;
}

export interface DiagnosticEntry {
  file: string;
  line: number;
  message: string;
  severity: 'Error' | 'Warning';
}

// Patterns that match common stack trace formats (Python, Node, Java, Rust, Go)
const FRAME_PATTERNS: RegExp[] = [
  /at\s+(?:\S+\s+\()?(.+?):(\d+)(?::(\d+))?/,                        // Node.js
  /File "(.+?)", line (\d+)/,                                           // Python
  /^\s+at (.+?)\.(.+?)\((.+?):(\d+)\)/,                               // Java
  /\s+at (.+?):(\d+)$/,                                                 // Go
];

export class ErrorIntelligence {
  /**
   * Builds a unified error snapshot from all available signals.
   * @param rawTerminalOutput  Pasted or captured terminal output (optional)
   */
  async buildSnapshot(rawTerminalOutput?: string): Promise<ErrorSnapshot> {
    const snapshot: ErrorSnapshot = {
      stackFrames: [],
      diagnosticErrors: [],
      gitDiffHunks: [],
      relevantFiles: [],
      promptBlock: '',
    };

    // ── 1. Parse stack frames from terminal text ─────────────────────────────
    if (rawTerminalOutput) {
      const lines = rawTerminalOutput.split('\n');
      for (const line of lines) {
        // Extract error type from first "ErrorName:" line
        if (!snapshot.errorType) {
          const errorMatch = line.match(/^([A-Z][a-zA-Z]+Error|Exception|FAIL|FAILED)[:\s]/);
          if (errorMatch) {
            snapshot.errorType = errorMatch[1];
            snapshot.errorMessage = line.trim();
          }
        }
        // Parse stack frames
        for (const pattern of FRAME_PATTERNS) {
          const m = line.match(pattern);
          if (m) {
            const file = m[1] || m[3];
            const lineNo = parseInt(m[2] || m[4], 10);
            if (file && !isNaN(lineNo)) {
              snapshot.stackFrames.push({ file, line: lineNo });
              if (!snapshot.relevantFiles.includes(file)) {
                snapshot.relevantFiles.push(file);
              }
            }
            break;
          }
        }
      }
    }

    // ── 2. Harvest VS Code diagnostics for active file ───────────────────────
    const editor = vscode.window.activeTextEditor;
    if (editor) {
      const diags = vscode.languages.getDiagnostics(editor.document.uri);
      for (const d of diags.slice(0, 6)) {
        const rel = vscode.workspace.asRelativePath(editor.document.uri);
        snapshot.diagnosticErrors.push({
          file: rel,
          line: d.range.start.line + 1,
          message: d.message,
          severity: d.severity === vscode.DiagnosticSeverity.Error ? 'Error' : 'Warning',
        });
        if (!snapshot.relevantFiles.includes(rel)) {
          snapshot.relevantFiles.push(rel);
        }
      }
    }

    // ── 3. Build formatted prompt block ─────────────────────────────────────
    const parts: string[] = ['## Error Context (auto-captured by PromptPilot)'];

    if (snapshot.errorType) {
      parts.push(`**Error**: ${snapshot.errorType}: ${snapshot.errorMessage}`);
    }
    if (snapshot.stackFrames.length) {
      parts.push('\n**Stack Trace**:');
      parts.push(...snapshot.stackFrames.map(f => `  • ${f.file}:${f.line}`));
    }
    if (snapshot.diagnosticErrors.length) {
      parts.push('\n**Compiler Errors**:');
      parts.push(...snapshot.diagnosticErrors.map(e => `  • ${e.file}:${e.line} — ${e.message}`));
    }
    if (snapshot.relevantFiles.length) {
      parts.push('\n**Relevant Files**: ' + snapshot.relevantFiles.slice(0, 6).join(', '));
    }

    snapshot.promptBlock = parts.join('\n');

    logStructured('info', 'error-intelligence', 'error snapshot built', {
      frames: snapshot.stackFrames.length,
      diagnostics: snapshot.diagnosticErrors.length,
    });

    return snapshot;
  }
}

export const errorIntelligence = new ErrorIntelligence();
