/**
 * STEP 7 — SyncStatusBar
 * Persistent, non-blocking UX indicator for local-first sync state.
 * Shows: Saved locally | Syncing… | Synced | Sync failed (Retry)
 * Only renders when LOCAL_FIRST flag is on.
 */
import { useCallback } from 'react';
import { CloudOff, Cloud, Loader2, CheckCircle2, AlertTriangle, RefreshCcw, Wifi, WifiOff } from 'lucide-react';
import { useSyncState, useRetryFailedMutations } from '../lib/sync/useLocalFirst';
import { useFeatureFlag } from '../lib/featureFlags';

// ── Format relative time ──────────────────────────────────────────────────────

function formatRelative(ts: number | null): string {
  if (!ts) return '';
  const diff = Date.now() - ts;
  if (diff < 10_000) return 'just now';
  if (diff < 60_000) return `${Math.floor(diff / 1000)}s ago`;
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)}m ago`;
  return `${Math.floor(diff / 3_600_000)}h ago`;
}

// ── State pill config ─────────────────────────────────────────────────────────

type PillConfig = {
  icon: React.ReactNode;
  label: string;
  subtext?: string;
  colorClass: string;
  pulse?: boolean;
};

// ── Component ─────────────────────────────────────────────────────────────────

interface SyncStatusBarProps {
  darkMode?: boolean;
  compact?: boolean; // compact = icon only, no label text
}

const SyncStatusBar: React.FC<SyncStatusBarProps> = ({ darkMode = false, compact = false }) => {
  const localFirstEnabled = useFeatureFlag('LOCAL_FIRST');
  const { isOnline, isSyncing, lastSyncedAt, pendingCount, failedCount } = useSyncState();
  const retry = useRetryFailedMutations();

  const handleRetry = useCallback(async () => {
    await retry();
  }, [retry]);

  if (!localFirstEnabled) return null;

  // ── Determine state ───────────────────────────────────────────────────────

  let pill: PillConfig;

  if (!isOnline) {
    pill = {
      icon: <WifiOff className="h-3.5 w-3.5" />,
      label: 'Offline',
      subtext: pendingCount > 0 ? `${pendingCount} queued` : 'Reads available',
      colorClass: darkMode
        ? 'bg-slate-800 border-slate-700 text-slate-400'
        : 'bg-slate-100 border-slate-200 text-slate-500',
    };
  } else if (failedCount > 0) {
    pill = {
      icon: <AlertTriangle className="h-3.5 w-3.5 text-amber-500" />,
      label: 'Sync failed',
      subtext: `${failedCount} error${failedCount > 1 ? 's' : ''}`,
      colorClass: darkMode
        ? 'bg-amber-950/30 border-amber-800 text-amber-400'
        : 'bg-amber-50 border-amber-200 text-amber-700',
    };
  } else if (isSyncing) {
    pill = {
      icon: <Loader2 className="h-3.5 w-3.5 animate-spin" />,
      label: 'Syncing…',
      subtext: pendingCount > 0 ? `${pendingCount} remaining` : undefined,
      colorClass: darkMode
        ? 'bg-blue-950/30 border-blue-800 text-blue-400'
        : 'bg-blue-50 border-blue-200 text-blue-700',
      pulse: true,
    };
  } else if (pendingCount > 0) {
    pill = {
      icon: <CloudOff className="h-3.5 w-3.5" />,
      label: 'Saved locally',
      subtext: `${pendingCount} pending sync`,
      colorClass: darkMode
        ? 'bg-indigo-950/30 border-indigo-800 text-indigo-400'
        : 'bg-indigo-50 border-indigo-200 text-indigo-700',
    };
  } else {
    pill = {
      icon: <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />,
      label: 'Synced',
      subtext: lastSyncedAt ? formatRelative(lastSyncedAt) : undefined,
      colorClass: darkMode
        ? 'bg-emerald-950/30 border-emerald-800 text-emerald-400'
        : 'bg-emerald-50 border-emerald-200 text-emerald-700',
    };
  }

  return (
    <div
      className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium transition-all duration-300 ${pill.colorClass} ${pill.pulse ? 'animate-pulse' : ''}`}
      title={`${pill.label}${pill.subtext ? ` — ${pill.subtext}` : ''}`}
    >
      {/* Online/Offline wifi icon */}
      {isOnline
        ? <Wifi className="h-3 w-3 text-emerald-400 opacity-70" />
        : <WifiOff className="h-3 w-3 opacity-50" />
      }

      {/* State icon */}
      {pill.icon}

      {!compact && (
        <>
          <span>{pill.label}</span>
          {pill.subtext && (
            <span className="opacity-60">{pill.subtext}</span>
          )}
        </>
      )}

      {/* Retry button */}
      {failedCount > 0 && isOnline && (
        <button
          onClick={handleRetry}
          className={`ml-1 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold transition-all ${
            darkMode
              ? 'bg-amber-800 hover:bg-amber-700 text-amber-200'
              : 'bg-amber-100 hover:bg-amber-200 text-amber-800'
          }`}
          title="Retry failed sync"
        >
          <RefreshCcw className="h-2.5 w-2.5" />
          Retry
        </button>
      )}
    </div>
  );
};

export default SyncStatusBar;
