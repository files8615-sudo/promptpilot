/**
 * STEP 5 — Semantic Diff Viewer (GitHub-level UX)
 * Word-level diffs, dark mode, fast for large text.
 */
import { useState } from 'react';
import ReactDiffViewer, { DiffMethod } from 'react-diff-viewer-continued';
import { GitCompare, Code, AlignLeft } from 'lucide-react';

const customStyles = (dark) => ({
  variables: {
    dark: {
      diffViewerBackground: '#0f172a',
      diffViewerColor: '#e2e8f0',
      addedBackground: '#052e16',
      addedColor: '#86efac',
      removedBackground: '#450a0a',
      removedColor: '#fca5a5',
      wordAddedBackground: '#14532d',
      wordRemovedBackground: '#7f1d1d',
      addedGutterBackground: '#052e16',
      removedGutterBackground: '#450a0a',
      gutterBackground: '#1e293b',
      gutterColor: '#64748b',
      codeFoldBackground: '#1e293b',
      codeFoldGutterBackground: '#1e293b',
      codeFoldContentColor: '#94a3b8',
    },
    light: {
      diffViewerBackground: '#f8fafc',
      diffViewerColor: '#0f172a',
      addedBackground: '#f0fdf4',
      addedColor: '#166534',
      removedBackground: '#fef2f2',
      removedColor: '#991b1b',
      wordAddedBackground: '#bbf7d0',
      wordRemovedBackground: '#fecaca',
      gutterBackground: '#f1f5f9',
      gutterColor: '#94a3b8',
    },
  },
  contentText: { fontSize: '13px', fontFamily: "'JetBrains Mono', 'Fira Code', monospace", lineHeight: '1.7' },
  wordDiff: { padding: '2px 0', borderRadius: '3px' },
});

export const DiffViewer = ({ oldValue = '', newValue = '', darkMode = false, title = '' }) => {
  const [mode, setMode] = useState('split');
  const [diffMethod, setDiffMethod] = useState(DiffMethod.WORDS);

  if (!oldValue && !newValue) return null;

  return (
    <div className={`rounded-2xl border overflow-hidden ${darkMode ? 'border-slate-700' : 'border-slate-200'}`}>
      {/* Header */}
      <div className={`flex items-center justify-between gap-3 px-4 py-3 border-b ${darkMode ? 'bg-slate-800 border-slate-700' : 'bg-slate-50 border-slate-200'}`}>
        <div className="flex items-center gap-2">
          <GitCompare className={`h-4 w-4 ${darkMode ? 'text-indigo-400' : 'text-indigo-600'}`} />
          <span className={`text-sm font-semibold ${darkMode ? 'text-white' : 'text-slate-900'}`}>
            {title || 'Prompt Diff'}
          </span>
          <span className={`text-xs px-2 py-0.5 rounded-full ${darkMode ? 'bg-indigo-900/40 text-indigo-300' : 'bg-indigo-100 text-indigo-700'}`}>
            word-level
          </span>
        </div>
        <div className="flex items-center gap-1">
          {/* View mode toggle */}
          <button
            onClick={() => setMode(mode === 'split' ? 'unified' : 'split')}
            className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-all ${
              darkMode ? 'bg-slate-700 text-slate-200 hover:bg-slate-600' : 'bg-white border border-slate-200 text-slate-600 hover:bg-slate-50'
            }`}
          >
            {mode === 'split' ? <AlignLeft className="h-3.5 w-3.5" /> : <Code className="h-3.5 w-3.5" />}
            {mode === 'split' ? 'Unified' : 'Split'}
          </button>
          {/* Diff method toggle */}
          <button
            onClick={() => setDiffMethod(diffMethod === DiffMethod.WORDS ? DiffMethod.CHARS : DiffMethod.WORDS)}
            className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-all ${
              darkMode ? 'bg-slate-700 text-slate-200 hover:bg-slate-600' : 'bg-white border border-slate-200 text-slate-600 hover:bg-slate-50'
            }`}
          >
            {diffMethod === DiffMethod.WORDS ? 'Char diff' : 'Word diff'}
          </button>
        </div>
      </div>

      {/* Labels */}
      {mode === 'split' && (
        <div className={`grid grid-cols-2 border-b text-xs font-semibold uppercase tracking-widest ${darkMode ? 'bg-slate-800/60 border-slate-700 text-slate-400' : 'bg-slate-50 border-slate-200 text-slate-500'}`}>
          <div className="px-4 py-2 border-r border-inherit">Original Prompt</div>
          <div className="px-4 py-2">Optimized Prompt</div>
        </div>
      )}

      {/* Diff */}
      <div className="overflow-auto max-h-[600px]">
        <ReactDiffViewer
          oldValue={oldValue}
          newValue={newValue}
          splitView={mode === 'split'}
          compareMethod={diffMethod}
          useDarkTheme={darkMode}
          styles={customStyles(darkMode)}
          hideLineNumbers={false}
          showDiffOnly={false}
        />
      </div>
    </div>
  );
};

export default DiffViewer;
