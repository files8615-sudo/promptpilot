import { useEffect, useState, useRef, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  ArrowRight, Wand2, Users, FileText, CheckCircle,
  Zap, ChevronDown, ShieldCheck, Sparkles, BarChart3,
  DollarSign, Clock, Hash, TrendingDown
} from 'lucide-react';
import LiveEstimator from './LiveEstimator';
import AIThinkingState from './AIThinkingState';

/* ── Workflow data ───────────────────────────────────────── */
const WORKFLOWS = [
  {
    id: 'support_automation',
    label: 'Support',
    fullLabel: 'Support Automation',
    icon: Users,
    color: '#10b981',
    glow: 'rgba(16,185,129,0.15)',
    metrics: { cost: '−38%', quality: '94%', latency: '−210ms' },
  },
  {
    id: 'document_extraction',
    label: 'Documents',
    fullLabel: 'Document Extraction',
    icon: FileText,
    color: '#38bdf8',
    glow: 'rgba(56,189,248,0.15)',
    metrics: { cost: '−52%', quality: '97%', latency: '−180ms' },
  },
  {
    id: 'compliance_review',
    label: 'Compliance',
    fullLabel: 'Compliance Review',
    icon: CheckCircle,
    color: '#818cf8',
    glow: 'rgba(129,140,248,0.15)',
    metrics: { cost: '−29%', quality: '98%', latency: '−95ms' },
  },
  {
    id: 'sales_copilot',
    label: 'Sales',
    fullLabel: 'Sales Copilot',
    icon: Zap,
    color: '#f59e0b',
    glow: 'rgba(245,158,11,0.15)',
    metrics: { cost: '−41%', quality: '91%', latency: '−320ms' },
  },
];

const SUGGESTIONS = [
  'Write an enterprise sales outreach email',
  'Generate a FastAPI route with JWT auth',
  'Draft a product launch announcement',
  'Create a technical specification document',
  'Write a LinkedIn thought leadership post',
  'Generate AI image prompt for product launch',
].sort(() => Math.random() - 0.5).slice(0, 3);

/* ── Animated counter ───────────────────────────────────── */
function AnimCounter({ value, prefix = '', suffix = '' }) {
  return (
    <motion.span
      key={value}
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}
      style={{ fontVariantNumeric: 'tabular-nums' }}
    >
      {prefix}{value}{suffix}
    </motion.span>
  );
}

const HomeView = ({
  darkMode, onSubmit, isLoading, selectedPrompt,
  onRequireLogin, historyItems = [], previewMode = false,
}) => {
  const [prompt, setPrompt] = useState(selectedPrompt || '');
  const [workflow, setWorkflow] = useState('support_automation');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [shadowMode, setShadowMode] = useState(false);
  const [audience, setAudience] = useState('');
  const [outputFormat, setOutputFormat] = useState('');
  const [tone, setTone] = useState('');
  const [domain, setDomain] = useState('');
  const textareaRef = useRef(null);
  const activeWf = WORKFLOWS.find(w => w.id === workflow);

  useEffect(() => { if (selectedPrompt) setPrompt(selectedPrompt); }, [selectedPrompt]);

  const handleSubmit = useCallback(() => {
    if (isLoading || !prompt.trim()) return;
    if (previewMode) { onRequireLogin?.(); return; }
    onSubmit({
      raw_prompt: prompt,
      enable_optimization: true,
      model_provider: 'auto',
      workflow_profile: workflow,
      deployment_mode: shadowMode ? 'shadow' : 'optimized',
      audience: audience.trim(),
      output_format: outputFormat.trim(),
      tone: tone.trim(),
      domain: domain.trim(),
    });
  }, [isLoading, prompt, previewMode, onRequireLogin, onSubmit, workflow, shadowMode, audience, outputFormat, tone, domain]);

  const handleKey = e => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); handleSubmit(); }
  };

  /* ── Shared input style ─────────────────────────────── */
  const inputCls = `w-full rounded-[10px] border px-3 py-2 text-[13px] outline-none transition-all duration-150 ${
    darkMode
      ? 'bg-white/[0.04] border-white/[0.08] text-slate-200 placeholder:text-slate-600 focus:border-indigo-500/50 focus:bg-white/[0.07]'
      : 'bg-white border-slate-200 text-slate-900 placeholder:text-slate-400 focus:border-indigo-400 shadow-sm'
  }`;

  return (
    <div
      className="relative flex min-h-[calc(100vh-56px)] flex-col items-center justify-center px-4 py-10"
      style={{ background: darkMode ? 'transparent' : 'transparent' }}
    >
      {/* Background accent orbs */}
      {darkMode && (
        <>
          <div className="pointer-events-none absolute left-1/4 top-0 h-[400px] w-[600px] -translate-x-1/2 rounded-full opacity-[0.07]"
            style={{ background: 'radial-gradient(circle, #6366f1 0%, transparent 70%)', filter: 'blur(60px)' }} />
          <div className="pointer-events-none absolute right-1/4 bottom-0 h-[300px] w-[400px] translate-x-1/2 rounded-full opacity-[0.05]"
            style={{ background: 'radial-gradient(circle, #7c3aed 0%, transparent 70%)', filter: 'blur(80px)' }} />
        </>
      )}

      <div className="relative w-full max-w-3xl">

        {/* ── Hero headline ───────────────────────────── */}
        <motion.div
          initial={{ opacity: 0, y: -12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.45, ease: [0.16, 1, 0.3, 1] }}
          className="mb-8 text-center"
        >
          {/* Status pill */}
          <div className="inline-flex items-center gap-2 rounded-full border px-3.5 py-1.5 text-[11.5px] font-semibold mb-5"
            style={{
              background: darkMode ? 'rgba(99,102,241,0.08)' : 'rgba(99,102,241,0.06)',
              border: '1px solid rgba(99,102,241,0.2)',
              color: darkMode ? '#a5b4fc' : '#4f46e5'
            }}
          >
            <span className="relative flex h-2 w-2">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-indigo-400 opacity-40" />
              <span className="relative inline-flex h-2 w-2 rounded-full bg-indigo-500" />
            </span>
            AI Optimization Engine · Enterprise
          </div>

          <h1 className={`text-display mb-4 ${darkMode ? 'text-white' : 'text-slate-900'}`}>
            Prove AI workflows{' '}
            <span className="text-gradient">earn their budget.</span>
          </h1>
          <p className={`text-[15px] max-w-xl mx-auto leading-relaxed ${darkMode ? 'text-slate-500' : 'text-slate-500'}`}>
            Optimize any prompt. Get before/after cost, quality, and latency proof in seconds.
          </p>
        </motion.div>

        {/* ── Workflow tabs ───────────────────────────── */}
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4, delay: 0.05, ease: [0.16, 1, 0.3, 1] }}
          className="flex items-center gap-2 mb-3 overflow-x-auto pb-1"
        >
          {WORKFLOWS.map(wf => (
            <button
              key={wf.id}
              onClick={() => setWorkflow(wf.id)}
              className={`flex items-center gap-2 rounded-[10px] px-3.5 py-2 text-[12.5px] font-semibold whitespace-nowrap transition-all duration-150 flex-shrink-0 ${
                workflow === wf.id
                  ? 'text-white'
                  : darkMode ? 'text-slate-500 hover:text-slate-300' : 'text-slate-400 hover:text-slate-700'
              }`}
              style={workflow === wf.id ? {
                background: `linear-gradient(135deg, ${wf.color}22, ${wf.color}15)`,
                border: `1px solid ${wf.color}35`,
                color: wf.color,
                boxShadow: `0 2px 12px ${wf.glow}`
              } : {
                background: darkMode ? 'rgba(255,255,255,0.03)' : 'rgba(0,0,0,0.03)',
                border: `1px solid ${darkMode ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)'}`,
              }}
            >
              <wf.icon className="h-3.5 w-3.5" />
              {wf.label}
            </button>
          ))}

          {/* Selected workflow metrics */}
          {activeWf && (
            <div className="ml-auto flex items-center gap-3 flex-shrink-0">
              {Object.entries(activeWf.metrics).map(([k, v]) => (
                <div key={k} className="text-center">
                  <p className={`text-[10px] font-semibold uppercase tracking-wide ${darkMode ? 'text-slate-700' : 'text-slate-400'}`}>{k}</p>
                  <p className="text-[13px] font-bold" style={{ color: activeWf.color }}>{v}</p>
                </div>
              ))}
            </div>
          )}
        </motion.div>

        {/* ── AI Thinking state ────────────────────────── */}
        <AnimatePresence>
          {isLoading && (
            <motion.div
              initial={{ opacity: 0, scale: 0.98 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.98 }}
              transition={{ duration: 0.25 }}
            >
              <AIThinkingState darkMode={darkMode} isVisible />
            </motion.div>
          )}
        </AnimatePresence>

        {/* ── Main input box ──────────────────────────── */}
        <AnimatePresence>
          {!isLoading && (
            <motion.div
              key="input"
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.3, delay: 0.08, ease: [0.16, 1, 0.3, 1] }}
              className="rounded-[20px] overflow-hidden transition-all duration-200"
              style={{
                background: darkMode ? '#0d1120' : '#ffffff',
                border: `1px solid ${darkMode ? 'rgba(255,255,255,0.08)' : '#e2e8f0'}`,
                boxShadow: darkMode
                  ? '0 4px 24px rgba(0,0,0,0.6), 0 1px 0 rgba(255,255,255,0.04) inset'
                  : '0 4px 24px rgba(99,102,241,0.06), 0 1px 4px rgba(0,0,0,0.06)',
              }}
            >
              {/* Top gradient line */}
              <div className="h-px w-full" style={{ background: 'linear-gradient(90deg, transparent 0%, rgba(99,102,241,0.4) 50%, transparent 100%)' }} />

              {/* Textarea */}
              <textarea
                ref={textareaRef}
                value={prompt}
                onChange={e => setPrompt(e.target.value)}
                onKeyDown={handleKey}
                disabled={isLoading}
                autoFocus
                placeholder="Describe the workflow, or paste the prompt you want to optimize…"
                rows={5}
                style={{
                  caretColor: '#6366f1',
                  fontFamily: 'var(--font-sans)',
                  minHeight: '130px',
                }}
                className={`w-full resize-none bg-transparent px-5 pt-4 pb-3 text-[14.5px] leading-[1.7] outline-none ${
                  darkMode ? 'text-slate-100 placeholder:text-slate-700' : 'text-slate-900 placeholder:text-slate-400'
                }`}
              />

              {/* Live estimator */}
              <div className="px-5 pb-3">
                <LiveEstimator promptText={prompt} darkMode={darkMode} />
              </div>

              {/* Context strip */}
              <div
                className="grid grid-cols-3 gap-0 border-t"
                style={{
                  borderTopColor: darkMode ? 'rgba(255,255,255,0.05)' : '#f1f5f9',
                  background: darkMode ? 'rgba(255,255,255,0.01)' : 'rgba(248,250,252,0.8)',
                }}
              >
                {/* Profile */}
                <div className="px-5 py-3 border-r" style={{ borderColor: darkMode ? 'rgba(255,255,255,0.04)' : '#f1f5f9' }}>
                  <p className={`text-[10px] font-bold uppercase tracking-[0.08em] mb-0.5 ${darkMode ? 'text-slate-700' : 'text-slate-400'}`}>Profile</p>
                  <p className={`text-[12.5px] font-semibold truncate`} style={{ color: activeWf?.color }}>
                    {activeWf?.fullLabel}
                  </p>
                </div>

                {/* Shadow toggle */}
                <label className={`flex items-center justify-between px-5 py-3 cursor-pointer border-r transition-colors ${
                  darkMode ? 'border-white/[0.04] hover:bg-white/[0.02]' : 'border-slate-100/80 hover:bg-slate-50'
                }`}>
                  <div>
                    <p className={`text-[10px] font-bold uppercase tracking-[0.08em] mb-0.5 ${darkMode ? 'text-slate-700' : 'text-slate-400'}`}>Shadow ROI</p>
                    <p className={`text-[12.5px] font-semibold ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>
                      {shadowMode ? 'Enabled' : 'Disabled'}
                    </p>
                  </div>
                  <div
                    className="relative h-5 w-9 rounded-full transition-colors duration-200 flex-shrink-0"
                    style={{ background: shadowMode ? '#6366f1' : darkMode ? '#1a2035' : '#e2e8f0' }}
                  >
                    <input type="checkbox" className="sr-only" checked={shadowMode} onChange={e => setShadowMode(e.target.checked)} />
                    <div
                      className="absolute top-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-all duration-200"
                      style={{ left: shadowMode ? '18px' : '2px' }}
                    />
                  </div>
                </label>

                {/* Stats */}
                <div className="px-5 py-3">
                  <p className={`text-[10px] font-bold uppercase tracking-[0.08em] mb-0.5 ${darkMode ? 'text-slate-700' : 'text-slate-400'}`}>Session Runs</p>
                  <p className={`text-[12.5px] font-semibold ${darkMode ? 'text-slate-300' : 'text-slate-700'}`}>
                    {historyItems.length} total
                  </p>
                </div>
              </div>

              {/* Action bar */}
              <div
                className="flex items-center justify-between gap-3 px-5 py-3 border-t"
                style={{ borderColor: darkMode ? 'rgba(255,255,255,0.05)' : '#f1f5f9' }}
              >
                {/* Kbd hint */}
                <div className="flex items-center gap-2">
                  <kbd className={`rounded-[5px] border px-1.5 py-0.5 text-[10.5px] font-mono ${
                    darkMode ? 'border-white/[0.1] bg-white/[0.04] text-slate-600' : 'border-slate-200 bg-slate-50 text-slate-400'
                  }`}>
                    ↵
                  </kbd>
                  <span className={`text-[12px] ${darkMode ? 'text-slate-700' : 'text-slate-400'}`}>
                    to analyze
                  </span>
                </div>

                <div className="flex items-center gap-2">
                  {/* Advanced toggle */}
                  <button
                    onClick={() => setShowAdvanced(p => !p)}
                    className={`inline-flex items-center gap-1.5 rounded-[9px] px-3 py-1.5 text-[12px] font-medium transition-all ${
                      darkMode
                        ? 'bg-white/[0.04] border border-white/[0.08] text-slate-500 hover:text-slate-300 hover:bg-white/[0.07]'
                        : 'bg-white border border-slate-200 text-slate-500 hover:text-slate-700 shadow-sm'
                    }`}
                  >
                    Context
                    <motion.span animate={{ rotate: showAdvanced ? 180 : 0 }} transition={{ duration: 0.2 }}>
                      <ChevronDown className="h-3 w-3" />
                    </motion.span>
                  </button>

                  {/* Submit */}
                  <motion.button
                    onClick={handleSubmit}
                    disabled={!prompt.trim() || isLoading}
                    whileHover={prompt.trim() ? { y: -1 } : {}}
                    whileTap={prompt.trim() ? { scale: 0.97 } : {}}
                    className="btn-primary btn-shimmer rounded-[10px] px-5 py-2 text-[13px]"
                  >
                    {shadowMode ? <ShieldCheck className="h-3.5 w-3.5" /> : <ArrowRight className="h-3.5 w-3.5" />}
                    {shadowMode ? 'Compare' : 'Analyze'}
                  </motion.button>
                </div>
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        {/* ── Advanced context ─────────────────────────── */}
        <AnimatePresence>
          {showAdvanced && !isLoading && (
            <motion.div
              key="adv"
              initial={{ opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: 'auto' }}
              exit={{ opacity: 0, height: 0 }}
              transition={{ duration: 0.25, ease: [0.16, 1, 0.3, 1] }}
              className="overflow-hidden mt-3"
            >
              <div
                className="rounded-[16px] border p-5"
                style={{
                  background: darkMode ? '#0d1120' : '#fff',
                  border: `1px solid ${darkMode ? 'rgba(255,255,255,0.07)' : '#e2e8f0'}`,
                }}
              >
                <p className={`text-[10.5px] font-bold uppercase tracking-[0.08em] mb-3 ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>
                  Advanced Context
                </p>
                <div className="grid grid-cols-2 gap-3">
                  <div><label className={`block text-[10px] font-semibold uppercase tracking-wide mb-1.5 ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>Audience</label>
                    <input value={audience} onChange={e => setAudience(e.target.value)} placeholder="e.g. SaaS founders" className={`${inputCls} input-base`} /></div>
                  <div><label className={`block text-[10px] font-semibold uppercase tracking-wide mb-1.5 ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>Output Format</label>
                    <input value={outputFormat} onChange={e => setOutputFormat(e.target.value)} placeholder="e.g. bullet list" className={`${inputCls} input-base`} /></div>
                  <div><label className={`block text-[10px] font-semibold uppercase tracking-wide mb-1.5 ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>Tone</label>
                    <input value={tone} onChange={e => setTone(e.target.value)} placeholder="e.g. professional" className={`${inputCls} input-base`} /></div>
                  <div><label className={`block text-[10px] font-semibold uppercase tracking-wide mb-1.5 ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>Domain</label>
                    <input value={domain} onChange={e => setDomain(e.target.value)} placeholder="e.g. fintech" className={`${inputCls} input-base`} /></div>
                </div>
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        {/* ── Suggestion chips ─────────────────────────── */}
        {!isLoading && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{ delay: 0.3, duration: 0.4 }}
            className="mt-4 flex flex-wrap gap-2 justify-center"
          >
            {SUGGESTIONS.map(s => (
              <motion.button
                key={s}
                onClick={() => { setPrompt(s); textareaRef.current?.focus(); }}
                whileHover={{ y: -2 }}
                className={`inline-flex items-center gap-2 rounded-full px-4 py-2 text-[12px] font-medium transition-all duration-150 border ${
                  darkMode
                    ? 'bg-white/[0.03] border-white/[0.07] text-slate-500 hover:border-indigo-500/25 hover:text-indigo-400 hover:bg-indigo-500/[0.06]'
                    : 'bg-white border-slate-200 text-slate-500 hover:border-indigo-200 hover:text-indigo-600 shadow-sm'
                }`}
              >
                <Wand2 className="h-3 w-3 opacity-50" />
                {s}
              </motion.button>
            ))}
          </motion.div>
        )}

        {/* ── Stats row ────────────────────────────────── */}
        {historyItems.length > 0 && !isLoading && (
          <motion.div
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.4, duration: 0.4 }}
            className="mt-6 grid grid-cols-3 gap-3"
          >
            {[
              { label: 'Analyses Run', value: historyItems.length, suffix: '', icon: BarChart3, color: '#818cf8' },
              { label: 'Cost Saved',   value: `$${(historyItems.length * 0.00085).toFixed(3)}`, suffix: '', icon: DollarSign, color: '#34d399' },
              { label: 'Time Saved',   value: `${(historyItems.length * 0.32).toFixed(1)}s`, suffix: '', icon: Clock, color: '#38bdf8' },
            ].map(stat => (
              <div
                key={stat.label}
                className="flex items-center gap-3 rounded-[14px] border px-4 py-3"
                style={{
                  background: darkMode ? 'rgba(255,255,255,0.02)' : '#fff',
                  border: `1px solid ${darkMode ? 'rgba(255,255,255,0.06)' : '#e2e8f0'}`,
                }}
              >
                <div className="h-8 w-8 flex items-center justify-center rounded-[9px] flex-shrink-0"
                  style={{ background: `${stat.color}18`, border: `1px solid ${stat.color}25` }}>
                  <stat.icon className="h-4 w-4" style={{ color: stat.color }} />
                </div>
                <div>
                  <p className={`text-[10px] font-bold uppercase tracking-wide ${darkMode ? 'text-slate-700' : 'text-slate-400'}`}>{stat.label}</p>
                  <p className={`text-[14px] font-bold ${darkMode ? 'text-white' : 'text-slate-900'}`}>{stat.value}</p>
                </div>
              </div>
            ))}
          </motion.div>
        )}
      </div>
    </div>
  );
};

export default HomeView;
