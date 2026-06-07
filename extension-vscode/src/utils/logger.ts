/**
 * utils/logger.ts
 * ─────────────────
 * Thin re-export wrapper — keeps `reliability.ts` as the canonical
 * implementation while giving imports a semantic path (`utils/logger`).
 */
export {
  logStructured,
  stringifyError,
  isAbortError,
  createAbortError,
  createAbortScope,
  raceWithAbort,
  sleep,
  getBackoffDelay,
  notifyAuthFailure,
  setAuthFailureHandler,
  isAuthStatus,
  isAuthCloseCode,
} from '../reliability';
