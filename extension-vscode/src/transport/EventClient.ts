/**
 * transport/EventClient.ts
 * ─────────────────────────
 * Re-export of the existing EventClient singleton under the new canonical path.
 * The implementation remains in `src/eventClient.ts` (unchanged) to preserve
 * all battle-tested WebSocket logic. This module is the new import target.
 */
export { eventClient, type PlatformEvent } from '../eventClient';
