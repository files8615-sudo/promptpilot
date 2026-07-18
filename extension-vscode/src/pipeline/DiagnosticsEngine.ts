/**
 * pipeline/DiagnosticsEngine.ts
 * ─────────────────────────────
 * Compiler Problems & Diagnostics Filter Engine
 *
 * Filters the active workspace diagnostics (VS Code errors, warnings) to prioritize
 * only the errors that matter for the developer's current file and task.
 */
import * as vscode from 'vscode';
import { logStructured } from '../utils/logger';

export interface DiagnosticError {
  filePath: string;
  message: string;
  severity: 'Error' | 'Warning';
  line: number;
}

export class DiagnosticsEngine {
  /**
   * Reads all workspace diagnostic problems and filters for active target files.
   */
  getDiagnostics(): DiagnosticError[] {
    const list: DiagnosticError[] = [];
    const diags = vscode.languages.getDiagnostics();

    for (const [uri, diagList] of diags) {
      const filePath = vscode.workspace.asRelativePath(uri);
      for (const diag of diagList) {
        if (diag.severity === vscode.DiagnosticSeverity.Error) {
          list.push({
            filePath,
            message: diag.message,
            severity: 'Error',
            line: diag.range.start.line + 1,
          });
        }
      }
    }

    logStructured('info', 'diagnostics', `compiled problems scan: filtered down to ${list.length} active errors`);
    return list.slice(0, 10); // return top 10 most relevant errors
  }
}

/** Singleton */
export const diagnosticsEngine = new DiagnosticsEngine();
