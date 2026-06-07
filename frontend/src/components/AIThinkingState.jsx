/**
 * AIThinkingState — shows when analysis is running
 * Streaming step-by-step reasoning with pulse, progress, and completion states.
 */
import { useEffect, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { CheckCircle, Circle, Loader2 } from 'lucide-react';

const STEPS = [
  { id: 'parse',    label: 'Parsing prompt structure',      detail: 'Tokenizing, detecting task type, language...' },
  { id: 'cost',     label: 'Estimating cost baseline',      detail: 'Calculating token count × model pricing...' },
  { id: 'optimize', label: 'Applying optimization pass',    detail: 'Removing ambiguity, compressing context...' },
  { id: 'score',    label: 'Evaluating quality delta',      detail: 'Running scoring engine on before/after...' },
  { id: 'output',   label: 'Generating optimized prompt',   detail: 'Formatting output with constraints applied...' },
];

const STEP_DURATION = 900; // ms per step

const AIThinkingState = ({ darkMode, isVisible }) => {
  const [activeStep, setActiveStep] = useState(0);
  const [completedSteps, setCompletedSteps] = useState([]);

  useEffect(() => {
    if (!isVisible) {
      setActiveStep(0);
      setCompletedSteps([]);
      return;
    }
    // advance steps on a timer
    const timers = STEPS.map((_, i) =>
      setTimeout(() => {
        setActiveStep(i + 1);
        setCompletedSteps(prev => [...prev, i]);
      }, (i + 1) * STEP_DURATION)
    );
    return () => timers.forEach(clearTimeout);
  }, [isVisible]);

  if (!isVisible) return null;

  return (
    <AnimatePresence>
      <motion.div
        key="thinking"
        initial={{ opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -8 }}
        transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}
        className={`rounded-2xl border p-6 ${
          darkMode
            ? 'border-indigo-500/20 bg-indigo-500/5'
            : 'border-indigo-100 bg-indigo-50/60'
        }`}
      >
        {/* Header */}
        <div className="flex items-center gap-3 mb-6">
          <div className="relative flex h-8 w-8 items-center justify-center">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-indigo-400 opacity-30" />
            <Loader2 className={`relative h-5 w-5 animate-spin ${darkMode ? 'text-indigo-400' : 'text-indigo-600'}`} />
          </div>
          <div>
            <p className={`text-[14px] font-bold ${darkMode ? 'text-white' : 'text-slate-900'}`}>
              Analyzing workflow…
            </p>
            <p className={`text-[12px] ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>
              This typically takes 3–8 seconds
            </p>
          </div>
          {/* Progress bar */}
          <div className="ml-auto w-24">
            <div className="progress-track">
              <motion.div
                className="progress-fill"
                animate={{ width: `${(completedSteps.length / STEPS.length) * 100}%` }}
                transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
              />
            </div>
            <p className={`text-[10px] mt-1 text-right ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>
              {completedSteps.length}/{STEPS.length}
            </p>
          </div>
        </div>

        {/* Steps */}
        <div className="space-y-1">
          {STEPS.map((step, i) => {
            const done = completedSteps.includes(i);
            const active = activeStep === i;

            return (
              <motion.div
                key={step.id}
                initial={{ opacity: 0.3 }}
                animate={{ opacity: done || active ? 1 : 0.4 }}
                transition={{ duration: 0.2 }}
                className={`flex items-start gap-3 rounded-xl px-4 py-2.5 transition-colors ${
                  active
                    ? darkMode ? 'bg-indigo-500/10' : 'bg-white shadow-sm border border-indigo-100'
                    : done
                      ? darkMode ? 'bg-white/2' : 'bg-white/60'
                      : ''
                }`}
              >
                {/* Icon */}
                <div className="mt-0.5 flex-shrink-0">
                  {done ? (
                    <CheckCircle className={`h-4 w-4 ${darkMode ? 'text-emerald-400' : 'text-emerald-600'}`} />
                  ) : active ? (
                    <Loader2 className={`h-4 w-4 animate-spin ${darkMode ? 'text-indigo-400' : 'text-indigo-600'}`} />
                  ) : (
                    <Circle className={`h-4 w-4 ${darkMode ? 'text-slate-700' : 'text-slate-300'}`} />
                  )}
                </div>

                {/* Content */}
                <div className="min-w-0">
                  <p className={`text-[13px] font-semibold ${
                    done
                      ? darkMode ? 'text-emerald-400' : 'text-emerald-700'
                      : active
                        ? darkMode ? 'text-white' : 'text-slate-900'
                        : darkMode ? 'text-slate-600' : 'text-slate-400'
                  }`}>
                    {step.label}
                  </p>
                  {(active || done) && (
                    <motion.p
                      initial={{ opacity: 0, height: 0 }}
                      animate={{ opacity: 1, height: 'auto' }}
                      className={`text-[11px] mt-0.5 ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}
                    >
                      {step.detail}
                    </motion.p>
                  )}
                </div>

                {/* Done timestamp */}
                {done && (
                  <span className={`ml-auto text-[10px] font-medium flex-shrink-0 ${darkMode ? 'text-emerald-600' : 'text-emerald-500'}`}>
                    done
                  </span>
                )}
              </motion.div>
            );
          })}
        </div>
      </motion.div>
    </AnimatePresence>
  );
};

export default AIThinkingState;
