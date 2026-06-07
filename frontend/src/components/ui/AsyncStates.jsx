/**
 * STEP 4 — Loading, Error, and Retry UI Primitives
 * Standardized async state components used across ALL views.
 */
import { AlertTriangle, RefreshCw, Loader2 } from 'lucide-react';

// ── Loading Skeleton ────────────────────────────────────

export const LoadingSkeleton = ({ lines = 3, className = '' }) => (
  <div className={`animate-pulse space-y-3 ${className}`}>
    {Array.from({ length: lines }).map((_, i) => (
      <div key={i} className="flex gap-3">
        {i === 0 && (
          <div className="h-10 w-10 flex-shrink-0 rounded-xl bg-slate-200 dark:bg-slate-700" />
        )}
        <div className="flex-1 space-y-2">
          <div
            className="h-4 rounded-lg bg-slate-200 dark:bg-slate-700"
            style={{ width: `${85 - i * 15}%` }}
          />
          {i === 0 && (
            <div className="h-3 w-2/3 rounded-lg bg-slate-200 dark:bg-slate-700" />
          )}
        </div>
      </div>
    ))}
  </div>
);

// ── Card Skeleton (for dashboard cards) ─────────────────

export const CardSkeleton = ({ count = 3 }) => (
  <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
    {Array.from({ length: count }).map((_, i) => (
      <div
        key={i}
        className="animate-pulse rounded-2xl border border-slate-200 bg-white p-6 dark:border-slate-700 dark:bg-slate-800"
      >
        <div className="mb-3 h-4 w-24 rounded-lg bg-slate-200 dark:bg-slate-700" />
        <div className="h-8 w-16 rounded-lg bg-slate-200 dark:bg-slate-700" />
        <div className="mt-4 h-3 w-full rounded-lg bg-slate-200 dark:bg-slate-700" />
        <div className="mt-2 h-3 w-3/4 rounded-lg bg-slate-200 dark:bg-slate-700" />
      </div>
    ))}
  </div>
);

// ── Page Spinner ────────────────────────────────────────

export const PageSpinner = ({ message = 'Loading...' }) => (
  <div className="flex flex-col items-center justify-center py-20">
    <Loader2 className="h-8 w-8 animate-spin text-indigo-600" />
    <p className="mt-3 text-sm text-slate-500">{message}</p>
  </div>
);

// ── Retry Button ────────────────────────────────────────

export const RetryButton = ({ onClick, label = 'Try Again', loading = false }) => (
  <button
    onClick={onClick}
    disabled={loading}
    className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-indigo-600 to-blue-600 px-5 py-2.5 text-sm font-semibold text-white shadow-md transition-all hover:from-indigo-500 hover:to-blue-500 hover:shadow-lg active:scale-95 disabled:opacity-50"
  >
    <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
    {loading ? 'Retrying...' : label}
  </button>
);

// ── Error Fallback ──────────────────────────────────────

export const ErrorFallback = ({
  title = 'Something went wrong',
  message = "We couldn't load this section. Please try again.",
  onRetry,
  retrying = false,
}) => (
  <div className="flex flex-col items-center justify-center rounded-2xl border border-red-200 bg-red-50 p-8 text-center dark:border-red-900/30 dark:bg-red-950/20">
    <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-red-100 dark:bg-red-900/30">
      <AlertTriangle className="h-6 w-6 text-red-500" />
    </div>
    <h3 className="text-lg font-semibold text-slate-900 dark:text-white">{title}</h3>
    <p className="mt-2 max-w-md text-sm text-slate-600 dark:text-slate-400">{message}</p>
    {onRetry && (
      <div className="mt-5">
        <RetryButton onClick={onRetry} loading={retrying} />
      </div>
    )}
  </div>
);

// ── Async View Wrapper ──────────────────────────────────

/**
 * Wraps any async data view with consistent loading/error/success states.
 *
 * Usage:
 *   <AsyncView loading={isLoading} error={error} onRetry={refetch}>
 *     <MyDataComponent data={data} />
 *   </AsyncView>
 */
export const AsyncView = ({
  loading = false,
  error = null,
  onRetry,
  retrying = false,
  skeleton,
  children,
}) => {
  if (loading) {
    return skeleton || <PageSpinner />;
  }

  if (error) {
    return (
      <ErrorFallback
        message={typeof error === 'string' ? error : 'An unexpected error occurred.'}
        onRetry={onRetry}
        retrying={retrying}
      />
    );
  }

  return <>{children}</>;
};
