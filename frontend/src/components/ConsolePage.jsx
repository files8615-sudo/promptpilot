import { useAppStore } from '../store/appStore';

/**
 * Console page — standalone route version of the inline "console" view.
 */
const ConsolePage = () => {
  const darkMode = useAppStore((s) => s.darkMode);

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <div
        className={`rounded-2xl border ${
          darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'
        } p-6 shadow-sm`}
      >
        <h3
          className={`text-lg font-semibold mb-2 ${
            darkMode ? 'text-white' : 'text-slate-900'
          }`}
        >
          Agent Console
        </h3>
        <p
          className={`text-sm ${
            darkMode ? 'text-slate-400' : 'text-slate-600'
          }`}
        >
          PromptPilot is ready to analyze your next prompt. Use the Analyze tab
          to create a new prompt and review the agent's suggestions.
        </p>
      </div>
      <div
        className={`rounded-2xl border ${
          darkMode ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'
        } p-6 shadow-sm`}
      >
        <h3
          className={`text-lg font-semibold mb-2 ${
            darkMode ? 'text-white' : 'text-slate-900'
          }`}
        >
          Performance Insights
        </h3>
        <p
          className={`text-sm ${
            darkMode ? 'text-slate-400' : 'text-slate-600'
          }`}
        >
          Agent recommendations appear after each analysis, including missing
          fields, suggested improvements, and quality scores.
        </p>
      </div>
    </div>
  );
};

export default ConsolePage;
