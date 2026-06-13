/**
 * STEP 4 — Worker Factory (lazy, typed, safe)
 * Wraps any Worker with Comlink and returns a typed proxy.
 * Workers are lazy-loaded (separate chunk per worker).
 */
import { wrap } from 'comlink';

// Cache worker instances to avoid recreating on every render
const workerCache = new Map<string, Worker>();

export type WorkerHandle<T> = {
  api: T;
  terminate: () => void;
};

/**
 * Creates (or retrieves cached) a typed Comlink-wrapped Worker.
 * @param factory - `() => new Worker(...)` — must be a factory for Vite bundling
 * @param cacheKey - unique key for this worker (for caching)
 */
export function createWorker<T>(
  factory: () => Worker,
  cacheKey: string
): WorkerHandle<T> {
  if (!workerCache.has(cacheKey)) {
    const worker = factory();
    workerCache.set(cacheKey, worker);
  }

  const worker = workerCache.get(cacheKey)!;
  const api = wrap<T>(worker);

  return {
    api,
    terminate: () => {
      worker.terminate();
      workerCache.delete(cacheKey);
    },
  };
}

/**
 * Safely checks if Workers are available in this environment.
 */
export function isWorkerAvailable(): boolean {
  try {
    return typeof Worker !== 'undefined';
  } catch {
    return false;
  }
}
