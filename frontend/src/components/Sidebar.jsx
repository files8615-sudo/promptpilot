import { NavLink } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  Brain, MessageSquare, ShieldCheck, HelpCircle, Trophy,
  Clock, BookOpen, BarChart3, Zap, Beaker, Activity,
  ChevronRight, KeyRound
} from 'lucide-react';

const NAV = [
  { to: '/',           label: 'Analyze',       icon: MessageSquare, badge: null },
  { to: '/console',    label: 'Agent Console', icon: ShieldCheck,   badge: null },
  { to: '/clarifying', label: 'Clarifying',    icon: HelpCircle,    badge: null },
  { to: '/scorecard',  label: 'Scorecard',     icon: Trophy,        badge: null },
  { to: '/history',    label: 'History',       icon: Clock,         badge: null },
  { to: '/library',    label: 'Prompt Library',icon: BookOpen,      badge: null },
  { to: '/analytics',  label: 'Analytics',     icon: BarChart3,     badge: null },
  { to: '/ab-test',    label: 'A/B Labs',      icon: Beaker,        badge: 'NEW' },
  { to: '/keys',       label: 'API Keys (BYOK)',icon: KeyRound,     badge: null },
  { to: '/pricing',    label: 'Pricing',       icon: Zap,           badge: null },
];

const Sidebar = ({ statusLabel, darkMode }) => {
  const isAnalyzing = statusLabel === 'Analyzing';

  return (
    <motion.aside
      initial={{ x: -240, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
      exit={{ x: -240, opacity: 0 }}
      transition={{ duration: 0.35, ease: [0.16, 1, 0.3, 1] }}
      className={`flex w-[220px] flex-shrink-0 flex-col ${darkMode ? 'sidebar-dark' : 'sidebar-light'}`}
      style={{ minHeight: '100vh', position: 'sticky', top: 0 }}
    >
      <div className="flex flex-col h-full overflow-y-auto">

        {/* ── Logo ─────────────────────────────────────────── */}
        <div className="px-4 pt-5 pb-4">
          <div className="flex items-center gap-2.5">
            {/* Logo mark */}
            <div className="relative flex-shrink-0">
              <div
                className="flex h-8 w-8 items-center justify-center rounded-[10px]"
                style={{
                  background: 'linear-gradient(135deg, #6366f1 0%, #4f46e5 50%, #7c3aed 100%)',
                  boxShadow: '0 2px 8px rgba(99,102,241,0.5), inset 0 1px 0 rgba(255,255,255,0.2)'
                }}
              >
                <Brain className="h-4 w-4 text-white" />
              </div>
              {/* Online indicator */}
              <span
                className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-current"
                style={{
                  background: isAnalyzing ? '#f59e0b' : '#10b981',
                  borderColor: darkMode ? '#0d1120' : '#fff'
                }}
              />
            </div>
            <div>
              <p className={`text-[13.5px] font-bold tracking-tight leading-none mb-0.5 ${darkMode ? 'text-white' : 'text-slate-900'}`}>
                PromptPilot
              </p>
              <p className={`text-[10.5px] font-medium ${darkMode ? 'text-slate-600' : 'text-slate-400'}`}>
                AI Co-Pilot
              </p>
            </div>
          </div>
        </div>

        {/* ── Status strip ──────────────────────────────────── */}
        <div className="px-3 pb-3">
          <div
            className="flex items-center gap-2.5 rounded-[10px] px-3 py-2"
            style={{
              background: isAnalyzing
                ? darkMode ? 'rgba(245,158,11,0.08)' : 'rgba(245,158,11,0.08)'
                : darkMode ? 'rgba(16,185,129,0.07)' : 'rgba(16,185,129,0.07)',
              border: `1px solid ${isAnalyzing
                ? 'rgba(245,158,11,0.18)'
                : 'rgba(16,185,129,0.18)'}`,
            }}
          >
            <span className="relative flex h-2 w-2 flex-shrink-0">
              {isAnalyzing && (
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-amber-400 opacity-60" />
              )}
              <span
                className="relative inline-flex h-2 w-2 rounded-full"
                style={{ background: isAnalyzing ? '#f59e0b' : '#10b981' }}
              />
            </span>
            <span className={`text-[12px] font-semibold flex-1 ${
              isAnalyzing ? 'text-amber-400' : darkMode ? 'text-emerald-400' : 'text-emerald-700'
            }`}>
              {isAnalyzing ? 'Analyzing…' : 'System ready'}
            </span>
            {isAnalyzing && (
              <Activity className="h-3 w-3 animate-pulse text-amber-400" />
            )}
          </div>
        </div>

        {/* ── Nav divider ───────────────────────────────────── */}
        <div className={`mx-4 mb-2 h-px ${darkMode ? 'bg-white/[0.05]' : 'bg-slate-100'}`} />

        {/* ── Navigation ────────────────────────────────────── */}
        <nav className="flex flex-col gap-0.5 px-2 flex-1">
          <p className={`text-[10px] font-bold uppercase tracking-[0.1em] mb-2 px-2 ${darkMode ? 'text-slate-700' : 'text-slate-400'}`}>
            Workspace
          </p>

          {NAV.map(({ to, label, icon: Icon, badge }) => (
            <NavLink
              key={to}
              to={to}
              end={to === '/'}
              className={({ isActive }) =>
                `nav-item ${isActive
                  ? darkMode ? 'nav-item-active-dark' : 'nav-item-active-light'
                  : darkMode ? 'nav-item-dark' : 'nav-item-light'
                }`
              }
            >
              {({ isActive }) => (
                <>
                  {/* Active indicator bar */}
                  {isActive && (
                    <motion.span
                      layoutId="sidebar-active-bar"
                      className="absolute left-0 top-1/2 -translate-y-1/2 h-4 w-[3px] rounded-r-full"
                      style={{ background: 'linear-gradient(180deg, #818cf8, #6366f1)' }}
                      transition={{ type: 'spring', stiffness: 600, damping: 40 }}
                    />
                  )}

                  <Icon className={`h-[14px] w-[14px] flex-shrink-0 ${
                    isActive
                      ? darkMode ? 'text-indigo-400' : 'text-indigo-600'
                      : darkMode ? 'text-slate-500' : 'text-slate-400'
                  }`} />
                  <span className="flex-1 text-[13px]">{label}</span>

                  {badge && (
                    <span className="text-[9px] font-bold bg-indigo-600 text-white px-1.5 py-0.5 rounded-full">
                      {badge}
                    </span>
                  )}

                  {isActive && (
                    <ChevronRight className={`h-3 w-3 opacity-40 ${darkMode ? 'text-indigo-400' : 'text-indigo-600'}`} />
                  )}
                </>
              )}
            </NavLink>
          ))}
        </nav>

        {/* ── Footer ────────────────────────────────────────── */}
        <div className={`mx-3 mt-4 mb-4 rounded-[10px] px-3 py-2.5 ${
          darkMode ? 'bg-white/[0.03] border border-white/[0.05]' : 'bg-slate-50 border border-slate-100'
        }`}>
          <div className="flex items-center justify-between">
            <div>
              <p className={`text-[11px] font-semibold ${darkMode ? 'text-slate-400' : 'text-slate-600'}`}>
                Enterprise Plan
              </p>
              <p className={`text-[10px] mt-0.5 ${darkMode ? 'text-slate-700' : 'text-slate-400'}`}>
                v2.6 · Unlimited
              </p>
            </div>
            <div
              className="h-6 w-6 flex items-center justify-center rounded-md"
              style={{ background: 'linear-gradient(135deg, #6366f1, #7c3aed)' }}
            >
              <Zap className="h-3 w-3 text-white" />
            </div>
          </div>
        </div>
      </div>
    </motion.aside>
  );
};

export default Sidebar;