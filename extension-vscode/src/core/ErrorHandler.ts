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
    logStructured('error', 'extension', 'unhandled promise rejection', {
      error: stringifyError(reason),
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
