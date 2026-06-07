/**
 * STEP 7 — Fluid Streaming Markdown Renderer
 * Zero layout shift, blinking cursor, auto-scroll, dark mode.
 */
import { useEffect, useRef, useCallback } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

// ── Typing cursor ────────────────────────────────────────

const TypingCursor = ({ darkMode }) => (
  <span
    className={`inline-block w-0.5 h-4 ml-0.5 align-middle animate-pulse-glow ${
      darkMode ? 'bg-indigo-400' : 'bg-indigo-600'
    }`}
    aria-hidden="true"
  />
);

// ── Custom markdown components ───────────────────────────

const makeComponents = (darkMode) => ({
  h1: ({ children }) => (
    <h1 className={`text-2xl font-bold mb-4 mt-6 ${darkMode ? 'text-white' : 'text-slate-900'}`}>{children}</h1>
  ),
  h2: ({ children }) => (
    <h2 className={`text-xl font-semibold mb-3 mt-5 ${darkMode ? 'text-white' : 'text-slate-900'}`}>{children}</h2>
  ),
  h3: ({ children }) => (
    <h3 className={`text-lg font-semibold mb-2 mt-4 ${darkMode ? 'text-slate-100' : 'text-slate-800'}`}>{children}</h3>
  ),
  p: ({ children }) => (
    <p className={`mb-3 leading-7 ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>{children}</p>
  ),
  ul: ({ children }) => (
    <ul className="mb-3 ml-4 space-y-1 list-disc marker:text-indigo-400">{children}</ul>
  ),
  ol: ({ children }) => (
    <ol className="mb-3 ml-4 space-y-1 list-decimal marker:text-indigo-400">{children}</ol>
  ),
  li: ({ children }) => (
    <li className={`leading-7 ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>{children}</li>
  ),
  code: ({ inline, children, className }) => {
    if (inline) {
      return (
        <code className={`px-1.5 py-0.5 rounded text-xs font-mono ${
          darkMode ? 'bg-slate-700 text-indigo-300' : 'bg-slate-100 text-indigo-700'
        }`}>
          {children}
        </code>
      );
    }
    return (
      <code className={`block p-4 rounded-xl text-sm font-mono overflow-x-auto mb-3 ${
        darkMode ? 'bg-slate-950 text-slate-200' : 'bg-slate-900 text-slate-100'
      } ${className || ''}`}>
        {children}
      </code>
    );
  },
  pre: ({ children }) => <pre className="mb-3 overflow-x-auto">{children}</pre>,
  blockquote: ({ children }) => (
    <blockquote className={`border-l-4 border-indigo-500 pl-4 my-3 italic ${
      darkMode ? 'text-slate-400' : 'text-slate-600'
    }`}>
      {children}
    </blockquote>
  ),
  strong: ({ children }) => (
    <strong className={`font-semibold ${darkMode ? 'text-white' : 'text-slate-900'}`}>{children}</strong>
  ),
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer"
      className="text-indigo-500 hover:text-indigo-400 underline underline-offset-2 transition-colors">
      {children}
    </a>
  ),
  table: ({ children }) => (
    <div className="overflow-x-auto mb-3">
      <table className={`w-full text-sm border-collapse rounded-xl overflow-hidden ${
        darkMode ? 'text-slate-300' : 'text-slate-700'
      }`}>{children}</table>
    </div>
  ),
  th: ({ children }) => (
    <th className={`px-4 py-2 text-left font-semibold border-b ${
      darkMode ? 'bg-slate-800 border-slate-600 text-white' : 'bg-slate-100 border-slate-200 text-slate-900'
    }`}>{children}</th>
  ),
  td: ({ children }) => (
    <td className={`px-4 py-2 border-b ${
      darkMode ? 'border-slate-700' : 'border-slate-200'
    }`}>{children}</td>
  ),
  hr: () => <hr className={`my-4 ${darkMode ? 'border-slate-700' : 'border-slate-200'}`} />,
});

// ── Auto-scroll hook ─────────────────────────────────────

export function useAutoScroll(streaming) {
  const ref = useRef(null);
  const userScrolled = useRef(false);

  const handleScroll = useCallback(() => {
    if (!ref.current) return;
    const { scrollTop, scrollHeight, clientHeight } = ref.current;
    // If user scrolled up more than 80px, stop auto-scrolling
    userScrolled.current = scrollHeight - scrollTop - clientHeight > 80;
  }, []);

  useEffect(() => {
    if (!streaming) { userScrolled.current = false; return; }
    if (userScrolled.current) return;
    if (ref.current) {
      ref.current.scrollTop = ref.current.scrollHeight;
    }
  });

  return { ref, handleScroll };
}

// ── Main StreamingMarkdown component ─────────────────────

export const StreamingMarkdown = ({
  content = '',
  streaming = false,
  darkMode = false,
  className = '',
  maxHeight = '500px',
}) => {
  const { ref, handleScroll } = useAutoScroll(streaming);

  return (
    <div
      ref={ref}
      onScroll={handleScroll}
      className={`overflow-y-auto prose prose-sm max-w-none ${className}`}
      style={{ maxHeight }}
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={makeComponents(darkMode)}
      >
        {content || ''}
      </ReactMarkdown>
      {streaming && <TypingCursor darkMode={darkMode} />}
    </div>
  );
};

export default StreamingMarkdown;
