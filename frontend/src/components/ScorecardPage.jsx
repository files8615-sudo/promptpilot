import { useAppStore } from '../store/appStore';

/**
 * Scorecard page — standalone route version.
 */
const ScorecardPage = () => {
  const darkMode = useAppStore((s) => s.darkMode);
  const historyItems = useAppStore((s) => s.historyItems);

  return (
    <div className="space-y-6">
      <div
        className={`rounded-2xl border ${
          darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'
        } p-6 shadow-sm`}
      >
        <h3
          className={`text-lg font-semibold mb-4 ${
            darkMode ? 'text-white' : 'text-slate-900'
          }`}
        >
          Scorecard
        </h3>
        <p
          className={`text-sm ${
            darkMode ? 'text-slate-400' : 'text-slate-600'
          } mb-6`}
        >
          Review quality scores and performance metrics from recent prompt
          analyses.
        </p>
        {historyItems.length > 0 ? (
          <div className="space-y-4">
            {historyItems.slice(0, 10).map(
              (item) =>
                item.analysis && (
                  <div
                    key={item.id}
                    className={`rounded-2xl border ${
                      darkMode
                        ? 'border-slate-600 bg-slate-700'
                        : 'border-slate-200 bg-white'
                    } p-4`}
                  >
                    <div className="flex items-center justify-between gap-3 mb-4">
                      <div>
                        <p
                          className={`text-sm font-semibold ${
                            darkMode ? 'text-white' : 'text-slate-900'
                          }`}
                        >
                          Analysis from{' '}
                          {new Date(item.created_at).toLocaleDateString()}
                        </p>
                        <p
                          className={`text-sm ${
                            darkMode ? 'text-slate-400' : 'text-slate-600'
                          }`}
                        >
                          Task:{' '}
                          {item.analysis.task_type?.replace('_', ' ') ||
                            'Unknown'}
                        </p>
                      </div>
                      <div className="text-right">
                        <p
                          className={`text-xs ${
                            darkMode ? 'text-slate-400' : 'text-slate-500'
                          }`}
                        >
                          Overall Score
                        </p>
                        <p
                          className={`text-lg font-bold ${
                            darkMode ? 'text-white' : 'text-slate-900'
                          }`}
                        >
                          {(
                            item.analysis.scorecards?.reduce(
                              (sum, s) => sum + (s.total_score || 0),
                              0
                            ) / (item.analysis.scorecards?.length || 1) || 0
                          ).toFixed(1)}
                          /10
                        </p>
                      </div>
                    </div>
                    {item.analysis.scorecards &&
                    item.analysis.scorecards.length > 0 ? (
                      <div className="grid gap-3 md:grid-cols-2">
                        {item.analysis.scorecards.map((scorecard, index) => (
                          <div
                            key={index}
                            className={`rounded-xl ${
                              darkMode ? 'bg-slate-600' : 'bg-slate-50'
                            } p-3`}
                          >
                            <div className="flex items-center justify-between gap-3">
                              <div>
                                <p
                                  className={`text-sm font-semibold ${
                                    darkMode ? 'text-white' : 'text-slate-900'
                                  } capitalize`}
                                >
                                  {scorecard.name?.replace('_', ' ') || 'Score'}
                                </p>
                                <p
                                  className={`text-xs ${
                                    darkMode
                                      ? 'text-slate-400'
                                      : 'text-slate-600'
                                  }`}
                                >
                                  {scorecard.summary ||
                                    'No summary available'}
                                </p>
                              </div>
                              <span
                                className={`rounded-full px-2 py-1 text-xs font-semibold ${
                                  scorecard.total_score >= 8
                                    ? 'bg-emerald-100 text-emerald-800'
                                    : scorecard.total_score >= 6
                                    ? 'bg-amber-100 text-amber-800'
                                    : 'bg-red-100 text-red-800'
                                }`}
                              >
                                {scorecard.total_score || 0}/10
                              </span>
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <p
                        className={`text-sm ${
                          darkMode ? 'text-slate-400' : 'text-slate-500'
                        }`}
                      >
                        No scorecards available for this analysis.
                      </p>
                    )}
                  </div>
                )
            )}
          </div>
        ) : (
          <p
            className={`text-sm ${
              darkMode ? 'text-slate-400' : 'text-slate-500'
            }`}
          >
            No analysis history available. Run some prompt analyses to see
            scorecards.
          </p>
        )}
      </div>
    </div>
  );
};

export default ScorecardPage;
