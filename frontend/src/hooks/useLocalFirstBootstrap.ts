/**
 * STEP 8 — useLocalFirstBootstrap
 * Initializes the local-first system on app startup:
 * 1. Opens IndexedDB connection
 * 2. Hydrates React Query from local DB (offline support)
 * 3. Starts sync engine
 * 4. Registers visibility/online listeners
 * 5. Cleans up on unmount
 *
 * Call once at root level, behind LOCAL_FIRST flag.
 */
import { useEffect, useRef } from 'react';
import { useFeatureFlag } from '../lib/featureFlags';
import { db } from '../lib/db/db';
import { startSyncEngine, stopSyncEngine } from '../lib/sync/syncEngine';
import { useHydrateFromDB } from '../lib/sync/useLocalFirst';

export function useLocalFirstBootstrap(): { ready: boolean } {
  const enabled = useFeatureFlag('LOCAL_FIRST');
  const startedRef = useRef(false);
  const hydrated = useHydrateFromDB();

  useEffect(() => {
    if (!enabled || startedRef.current) return;
    startedRef.current = true;

    // Verify DB is accessible (guards against private browsing restrictions)
    db.open().then(() => {
      startSyncEngine();
    }).catch((err) => {
      console.error('[LocalFirst] IndexedDB unavailable:', err);
    });

    return () => {
      stopSyncEngine();
      startedRef.current = false;
    };
  }, [enabled]);

  return { ready: !enabled || hydrated };
}
