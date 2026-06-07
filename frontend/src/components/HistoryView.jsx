import HistoryDataGrid from './HistoryDataGrid';
import { useFeatureFlag } from '../lib/featureFlags';

/**
 * HistoryView — P1 enhanced.
 * Replaces the basic card grid with HistoryDataGrid when DATA_GRID flag is on.
 * Falls back to original cards if flag is off — zero breaking changes.
 */
const HistoryView = ({ historyItems, darkMode, isAuthenticated, onRequireLogin, onViewHistoryItem }) => {
  const dataGridEnabled = useFeatureFlag('DATA_GRID');

  if (dataGridEnabled) {
    return (
      <div className="space-y-6">
        <HistoryDataGrid
          historyItems={historyItems}
          darkMode={darkMode}
          isAuthenticated={isAuthenticated}
          onRequireLogin={onRequireLogin}
          onViewHistoryItem={onViewHistoryItem}
        />
      </div>
    );
  }

  // ── Original fallback layout (unchanged) ────────────────────────────────

  return (
    <div className="space-y-6">

      {!isAuthenticated && (
        <div className={`rounded-2xl border p-5 shadow-sm flex flex-col sm:flex-row items-center justify-between gap-4 transition-colors ${darkMode ? 'border-indigo-800 bg-indigo-950/30' : 'border-indigo-200 bg-indigo-50'}`}>
          <div>
            <h4 className={`font-bold text-base ${darkMode ? 'text-indigo-300' : 'text-indigo-900'}`}>Cloud Sync Disabled</h4>
            <p className={`text-sm mt-0.5 ${darkMode ? 'text-indigo-400' : 'text-indigo-700'}`}>Your prompt history is currently only saved to this device. Sign in to synchronize your data automatically.</p>
          </div>
          <button onClick={onRequireLogin} className="shrink-0 px-5 py-2 font-semibold text-sm rounded-xl transition bg-indigo-600 hover:bg-indigo-500 text-white shadow-sm hover:shadow-md">
            Sign In to Sync
          </button>
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        {historyItems.length > 0 ? (
          historyItems.map((item) => (
            <div
              key={item.id}
              className={`rounded-2xl border ${darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'} p-6 shadow-sm cursor-pointer hover:shadow-md transition-shadow`}
              onClick={() => onViewHistoryItem?.(item)}
            >
              <div className="flex items-center justify-between gap-3">
                <div>
                  <p className={`text-sm ${darkMode ? 'text-slate-400' : 'text-slate-500'}`}>History</p>
                  <h3 className={`text-lg font-semibold ${darkMode ? 'text-white' : 'text-slate-900'}`}>
                    {item.analysis.task_type?.replace('_', ' ') || 'Prompt History'}
                  </h3>
                </div>
                <span className={`rounded-full px-3 py-1 text-xs ${darkMode ? 'bg-slate-700 text-slate-300' : 'bg-slate-100 text-slate-600'}`}>
                  {new Date(item.created_at).toLocaleDateString()}
                </span>
              </div>
              <div className={`mt-4 text-sm ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>
                <p className="mb-2 font-medium">Raw prompt</p>
                <pre className={`whitespace-pre-wrap rounded-xl p-3 text-sm ${darkMode ? 'bg-slate-700 text-slate-100' : 'bg-slate-50 text-slate-700'}`}>
                  {item.raw_prompt?.slice(0, 200)}{item.raw_prompt?.length > 200 ? '...' : ''}
                </pre>
              </div>
              <div className={`mt-4 text-sm ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>
                <p className="mb-2 font-medium">Optimized prompt</p>
                <pre className={`whitespace-pre-wrap rounded-xl p-3 text-sm ${darkMode ? 'bg-slate-700 text-slate-100' : 'bg-slate-50 text-slate-700'}`}>
                  {item.best_prompt?.slice(0, 200)}{item.best_prompt?.length > 200 ? '...' : ''}
                </pre>
              </div>
            </div>
          ))
        ) : (
          <div className={`rounded-2xl border ${darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'} p-6 shadow-sm ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>
            <h3 className="text-lg font-semibold mb-2">History is empty</h3>
            <p className="text-sm text-slate-600 dark:text-slate-400">Run a prompt analysis to begin tracking your history.</p>
          </div>
        )}
      </div>
    </div>
  );
};

export default HistoryView;