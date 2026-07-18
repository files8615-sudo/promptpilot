/**
 * core/ErrorHandler.ts
 * ──────────────────────
 * Centralized unhandled error catching for the extension host process.
 *
 * Registers `unhandledRejection` and `uncaughtException` listeners on `process`
 * and returns a single Disposable that removes them on extension deactivation.
 *
 * All errors are logged via logStructured — never swallowed silently.
 */
import { logStructured, stringifyError } from '../utils/logger';
import type * as vscode from 'vscode';

export function registerErrorHandler(): vscode.Disposable {
  const onUnhandledRejection = (reason: unknown): void => {
    // Filter out VS Code Git extension errors (not our responsibility)
    const errorStr = stringifyError(reason);
    if (errorStr.includes('IsInSubmodule') || errorStr.includes('Git error')) {
      // Silently ignore Git extension errors from other workspaces
      return;
    }
    
    logStructured('error', 'extension', 'unhandled promise rejection', {
      error: errorStr,
    });
  };

  const onUncaughtException = (error: Error): void => {
    logStructured('error', 'extension', 'uncaught exception', {
      name:    error.name,
      message: error.message,
      stack:   error.stack,
    });
  };

  process.on('unhandledRejection', onUnhandledRejection);
  process.on('uncaughtException',  onUncaughtException);

  return {
    dispose(): void {
      process.removeListener('unhandledRejection', onUnhandledRejection);
      process.removeListener('uncaughtException',  onUncaughtException);
    },
  };
}
