/**
 * STEP 5 — useWorkerTask hook
 * Generic, typed hook for offloading tasks to a Comlink-wrapped Worker.
 * Features:
 * - Lazy worker init (only when first task runs)
 * - Auto-cancel on unmount
 * - Timeout → auto-fallback signal
 * - Error → propagated to caller
 * - Performance tracking
 */
import { useEffect, useRef, useState, useCallback } from 'react';
import type { PerfMark } from '../../workers/types';

type TaskState<O> = {
  result: O | null;
  loading: boolean;
  error: unknown;
  perfMark: PerfMark | null;
};

type WorkerTaskOptions = {
  timeoutMs?: number;      // default 5000ms — fallback trigger
  enabled?: boolean;       // disable to skip worker entirely
  taskId?: string;         // for perf tracking
  inputSize?: number;      // chars / rows — for instrumentation
};

/**
 * useWorkerTask<I, O>
 *
 * @param run     - async function that calls the worker API
 * @param input   - the input to pass (triggers re-run when changed)
 * @param options - timeout, enable flag, instrumentation
 */
export function useWorkerTask<I, O>(
  run: (input: I) => Promise<O>,
  input: I | null,
  options: WorkerTaskOptions = {}
): TaskState<O> {
  const {
    timeoutMs = 5000,
    enabled = true,
    taskId = 'unknown',
    inputSize = 0,
  } = options;

  const [state, setState] = useState<TaskState<O>>({
    result: null,
    loading: false,
    error: null,
    perfMark: null,
  });

  const mountedRef = useRef(true);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; };
  }, []);

  useEffect(() => {
    if (!enabled || input == null) return;

    // Cancel previous task
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setState((s) => ({ ...s, loading: true, error: null }));

    const wallStart = performance.now();

    // Timeout race
    const timeoutId = setTimeout(() => {
      controller.abort();
    }, timeoutMs);

    (async () => {
      try {
        const result = await Promise.race([
          run(input),
          new Promise<never>((_, reject) => {
            controller.signal.addEventListener('abort', () =>
              reject(new Error(`Worker task "${taskId}" timed out after ${timeoutMs}ms`))
            );
          }),
        ]);

        if (!mountedRef.current || controller.signal.aborted) return;

        const durationMs = performance.now() - wallStart;

        // Emit performance mark
        try {
          performance.mark(`worker-${taskId}-end`);
          performance.measure(`worker-${taskId}`, { duration: durationMs });
        } catch { /* non-critical */ }

        const perfMark: PerfMark = {
          taskId,
          durationMs,
          workerUsed: true,
          inputSize,
        };

        setState({ result, loading: false, error: null, perfMark });
      } catch (err) {
        if (!mountedRef.current) return;
        setState((s) => ({ ...s, loading: false, error: err }));
      } finally {
        clearTimeout(timeoutId);
      }
    })();

    return () => {
      controller.abort();
      clearTimeout(timeoutId);
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, JSON.stringify(input)]);

  return state;
}

/**
 * useDebouncedValue — prevents hammering the worker on every keystroke
 */
export function useDebouncedValue<T>(value: T, delayMs = 150): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), delayMs);
    return () => clearTimeout(id);
  }, [value, delayMs]);
  return debounced;
}
