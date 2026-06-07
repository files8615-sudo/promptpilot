import { useAppStore } from '../store/appStore';

/**
 * Clarifying Questions page — standalone route version.
 */
const ClarifyingPage = () => {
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
          Clarifying Questions
        </h3>
        <p
          className={`text-sm ${
            darkMode ? 'text-slate-400' : 'text-slate-600'
          } mb-6`}
        >
          Review clarifying questions from recent prompt analyses to improve
          your prompts.
        </p>
        {historyItems.length > 0 ? (
          <div className="space-y-4">
            {historyItems.slice(0, 10).map(
              (item) =>
                item.analysis?.clarifying_questions &&
                item.analysis.clarifying_questions.length > 0 && (
                  <div
                    key={item.id}
                    className={`rounded-2xl border ${
                      darkMode
                        ? 'border-slate-600 bg-slate-700'
                        : 'border-slate-200 bg-white'
                    } p-4`}
                  >
                    <div className="flex items-center justify-between gap-3 mb-3">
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
                    </div>
                    <div className="space-y-2">
                      {item.analysis.clarifying_questions.map(
                        (question, index) => (
                          <div
                            key={index}
                            className={`rounded-xl p-3 text-sm ${
                              darkMode
                                ? 'bg-slate-600 text-slate-100'
                                : 'bg-slate-50 text-slate-700'
                            }`}
                          >
                            {question}
                          </div>
                        )
                      )}
                    </div>
                  </div>
                )
            )}
            {historyItems.filter(
              (item) =>
                item.analysis?.clarifying_questions &&
                item.analysis.clarifying_questions.length > 0
            ).length === 0 && (
              <p
                className={`text-sm ${
                  darkMode ? 'text-slate-400' : 'text-slate-500'
                }`}
              >
                No clarifying questions found in recent analyses.
              </p>
            )}
          </div>
        ) : (
          <p
            className={`text-sm ${
              darkMode ? 'text-slate-400' : 'text-slate-500'
            }`}
          >
            No analysis history available. Run some prompt analyses to see
            clarifying questions.
          </p>
        )}
      </div>
    </div>
  );
};

export default ClarifyingPage;
