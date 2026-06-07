type LogLevel = 'debug' | 'info' | 'warn' | 'error';

type LogMeta = Record<string, unknown>;

type AuthFailureHandler = (reason: string, meta?: LogMeta) => void | Promise<void>;

let authFailureHandler: AuthFailureHandler | null = null;

export function setAuthFailureHandler(handler: AuthFailureHandler | null): void {
  authFailureHandler = handler;
}

export async function notifyAuthFailure(reason: string, meta: LogMeta = {}): Promise<void> {
  logStructured('warn', 'auth', reason, meta);
  try {
    await authFailureHandler?.(reason, meta);
  } catch (error) {
    logStructured('error', 'auth', 'auth failure handler threw', { reason, error: stringifyError(error) });
  }
}

export function logStructured(level: LogLevel, source: string, message: string, meta: LogMeta = {}): void {
  const payload = {
    source,
    message,
    ...meta,
  };
  const line = JSON.stringify(payload, (_key, value) => {
    if (value instanceof Error) {
      return {
        name: value.name,
        message: value.message,
        stack: value.stack,
      };
    }
    return value;
  });

  const output = `[${source}] ${message} ${line}`;
  switch (level) {
    case 'debug':
      console.debug(output);
      break;
    case 'info':
      console.info(output);
      break;
    case 'warn':
      console.warn(output);
      break;
    default:
      console.error(output);
      break;
  }
}

export function stringifyError(error: unknown): string {
  if (error instanceof Error) {
    return error.message;
  }
  return String(error);
}

export function isAbortError(error: unknown): boolean {
  return error instanceof Error
    && (error.name === 'AbortError' || error.message.toLowerCase().includes('aborted'));
}

export function createAbortError(message = 'Operation aborted'): Error {
  const error = new Error(message);
  error.name = 'AbortError';
  return error;
}

export function isAuthStatus(status?: number): boolean {
  return status === 401 || status === 403 || status === 419 || status === 4401 || status === 4403;
}

export function isAuthCloseCode(code?: number): boolean {
  return code === 4001 || code === 4003 || code === 4401 || code === 4403 || code === 1008;
}

export function createAbortScope(options: {
  parent?: AbortSignal;
  timeoutMs?: number;
  timeoutMessage?: string;
} = {}): { controller: AbortController; signal: AbortSignal; cleanup: () => void } {
  const controller = new AbortController();
  const cleanupTasks: Array<() => void> = [];

  if (options.parent) {
    if (options.parent.aborted) {
      controller.abort(options.parent.reason);
    } else {
      const onAbort = (): void => {
        controller.abort(options.parent?.reason ?? createAbortError());
      };
      options.parent.addEventListener('abort', onAbort, { once: true });
      cleanupTasks.push(() => options.parent?.removeEventListener('abort', onAbort));
    }
  }

  let timeoutId: ReturnType<typeof setTimeout> | null = null;
  if (typeof options.timeoutMs === 'number' && options.timeoutMs > 0) {
    timeoutId = setTimeout(() => {
      controller.abort(createAbortError(options.timeoutMessage ?? `Timed out after ${options.timeoutMs}ms`));
    }, options.timeoutMs);
  }

  const cleanup = (): void => {
    if (timeoutId !== null) {
      clearTimeout(timeoutId);
      timeoutId = null;
    }
    for (const task of cleanupTasks.splice(0)) {
      try {
        task();
      } catch {
        // best-effort cleanup
      }
    }
  };

  return { controller, signal: controller.signal, cleanup };
}

export async function raceWithAbort<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) {
    return promise;
  }

  if (signal.aborted) {
    throw signal.reason instanceof Error ? signal.reason : createAbortError();
  }

  return await new Promise<T>((resolve, reject) => {
    const onAbort = (): void => {
      reject(signal.reason instanceof Error ? signal.reason : createAbortError());
    };

    signal.addEventListener('abort', onAbort, { once: true });
    promise.then(
      (value) => {
        signal.removeEventListener('abort', onAbort);
        resolve(value);
      },
      (error) => {
        signal.removeEventListener('abort', onAbort);
        reject(error);
      }
    );
  });
}

export async function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  if (ms <= 0) {
    return;
  }

  await raceWithAbort(
    new Promise<void>((resolve) => {
      setTimeout(resolve, ms);
    }),
    signal
  );
}

export function getBackoffDelay(attempt: number, options: { baseMs: number; maxMs: number; jitterMs: number }): number {
  const boundedAttempt = Math.max(0, attempt);
  const exponential = Math.min(options.baseMs * 2 ** boundedAttempt, options.maxMs);
  const jitter = Math.random() * options.jitterMs;
  return Math.min(exponential + jitter, options.maxMs);
}