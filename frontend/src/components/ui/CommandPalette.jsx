/**
 * CommandPalette — ⌘K global action system
 * Spotlight-style: keyboard-first, instant feedback, clean overlay.
 */
import { useEffect, useState, useCallback } from 'react';
import { Command } from 'cmdk';
import { useNavigate } from 'react-router-dom';
import { useAppStore } from '../../store/appStore';
import {
  Home, BarChart3, Clock, BookOpen, Zap, Beaker, Moon, Sun,
  Search, ArrowRight, ShieldCheck, HelpCircle, Trophy, LogIn,
  Command as CommandIcon, Hash, FileText, Users, CheckCircle
} from 'lucide-react';
import './CommandPalette.css';

const ROUTES = [
  { label: 'Analyze Prompt',       to: '/',           icon: Home,         group: 'Navigate' },
  { label: 'Agent Console',        to: '/console',    icon: ShieldCheck,  group: 'Navigate' },
  { label: 'Clarifying Questions', to: '/clarifying', icon: HelpCircle,   group: 'Navigate' },
  { label: 'Scorecard',            to: '/scorecard',  icon: Trophy,       group: 'Navigate' },
  { label: 'Analytics Dashboard',  to: '/analytics',  icon: BarChart3,    group: 'Navigate' },
  { label: 'Prompt History',       to: '/history',    icon: Clock,        group: 'Navigate' },
  { label: 'Expert Library',       to: '/library',    icon: BookOpen,     group: 'Navigate' },
  { label: 'A/B Labs',             to: '/ab-test',    icon: Beaker,       group: 'Navigate' },
  { label: 'Pricing & Plans',      to: '/pricing',    icon: Zap,          group: 'Navigate' },
];

const WORKFLOWS = [
  { label: 'Run: Support Automation',    icon: Users,       hint: '−38% cost' },
  { label: 'Run: Document Extraction',   icon: FileText,    hint: '−52% tokens' },
  { label: 'Run: Compliance Review',     icon: CheckCircle, hint: '98% accuracy' },
];

export const CommandPalette = () => {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState('');
  const navigate = useNavigate();
  const darkMode       = useAppStore(s => s.darkMode);
  const toggleDarkMode = useAppStore(s => s.toggleDarkMode);
  const openAuth       = useAppStore(s => s.openAuth);
  const historyItems   = useAppStore(s => s.historyItems);

  // ⌘K / Ctrl+K shortcut
  useEffect(() => {
    const handler = e => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault();
        setOpen(prev => !prev);
        setSearch('');
      }
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, []);

  const run = useCallback(fn => {
    setOpen(false);
    setSearch('');
    setTimeout(fn, 80); // let close animation play
  }, []);

  if (!open) return null;

  const bg   = darkMode ? '#0d1526' : '#ffffff';
  const border = darkMode ? 'rgba(255,255,255,0.08)' : '#e2e8f0';
  const shadow = darkMode
    ? '0 25px 50px rgba(0,0,0,0.8), 0 0 0 1px rgba(255,255,255,0.06)'
    : '0 20px 40px rgba(0,0,0,0.12), 0 0 0 1px rgba(0,0,0,0.05)';

  return (
    <div
      className="fixed inset-0 z-[9999] flex items-start justify-center pt-[14vh] px-4"
      onClick={() => setOpen(false)}
    >
      {/* Backdrop */}
      <div className="absolute inset-0 bg-black/50" style={{ backdropFilter: 'blur(4px)' }} />

      {/* Panel */}
      <div
        className="relative w-full max-w-xl overflow-hidden animate-scale-in"
        style={{
          background: bg,
          border: `1px solid ${border}`,
          borderRadius: '16px',
          boxShadow: shadow,
        }}
        onClick={e => e.stopPropagation()}
      >
        <Command label="Command Palette" shouldFilter loop>
          {/* Search input */}
          <div className={`flex items-center gap-3 px-4 py-3.5 border-b ${darkMode ? 'border-white/07' : 'border-slate-100'}`}>
            <Search className={`h-4 w-4 flex-shrink-0 ${darkMode ? 'text-slate-500' : 'text-slate-400'}`} />
            <Command.Input
              autoFocus
              value={search}
              onValueChange={setSearch}
              placeholder="Search pages, actions, history…"
              className={`flex-1 bg-transparent text-[14px] outline-none ${darkMode ? 'text-white placeholder:text-slate-600' : 'text-slate-900 placeholder:text-slate-400'}`}
            />
            <kbd className={`hidden sm:flex items-center rounded px-2 py-1 text-[11px] font-mono ${darkMode ? 'bg-white/6 text-slate-500' : 'bg-slate-100 text-slate-400'}`}>
              ESC
            </kbd>
          </div>

          <Command.List className="max-h-[380px] overflow-y-auto p-1.5">
            <Command.Empty className={`py-10 text-center text-[13px] ${darkMode ? 'text-slate-500' : 'text-slate-400'}`}>
              No results for "{search}"
            </Command.Empty>

            {/* Navigate */}
            <Command.Group heading="Navigate">
              {ROUTES.map(({ label, to, icon: Icon }) => (
                <Command.Item
                  key={to}
                  value={label}
                  onSelect={() => run(() => navigate(to))}
                  className={`cmd-item ${darkMode ? 'cmd-item-dark' : 'cmd-item-light'}`}
                >
                  <Icon className={`h-4 w-4 flex-shrink-0 ${darkMode ? 'text-slate-500' : 'text-slate-400'}`} />
                  <span className="flex-1 text-[13.5px]">{label}</span>
                  <ArrowRight className="h-3.5 w-3.5 opacity-30" />
                </Command.Item>
              ))}
            </Command.Group>

            {/* Quick run */}
            <Command.Group heading="Quick Run">
              {WORKFLOWS.map(({ label, icon: Icon, hint }) => (
                <Command.Item
                  key={label}
                  value={label}
                  onSelect={() => run(() => navigate('/'))}
                  className={`cmd-item ${darkMode ? 'cmd-item-dark' : 'cmd-item-light'}`}
                >
                  <Icon className={`h-4 w-4 flex-shrink-0 ${darkMode ? 'text-indigo-500' : 'text-indigo-400'}`} />
                  <span className="flex-1 text-[13.5px]">{label}</span>
                  <span className={`text-[11px] font-semibold ${darkMode ? 'text-emerald-500' : 'text-emerald-600'}`}>{hint}</span>
                </Command.Item>
              ))}
            </Command.Group>

            {/* Actions */}
            <Command.Group heading="Actions">
              <Command.Item
                value="toggle dark mode light mode theme"
                onSelect={() => run(toggleDarkMode)}
                className={`cmd-item ${darkMode ? 'cmd-item-dark' : 'cmd-item-light'}`}
              >
                {darkMode
                  ? <Sun className="h-4 w-4 text-amber-400" />
                  : <Moon className="h-4 w-4 text-indigo-500" />
                }
                <span className="flex-1 text-[13.5px]">{darkMode ? 'Switch to Light Mode' : 'Switch to Dark Mode'}</span>
              </Command.Item>
              <Command.Item
                value="sign in login account"
                onSelect={() => run(() => openAuth('login'))}
                className={`cmd-item ${darkMode ? 'cmd-item-dark' : 'cmd-item-light'}`}
              >
                <LogIn className={`h-4 w-4 ${darkMode ? 'text-slate-500' : 'text-slate-400'}`} />
                <span className="flex-1 text-[13.5px]">Sign In</span>
              </Command.Item>
            </Command.Group>

            {/* Recent prompts */}
            {historyItems.length > 0 && (
              <Command.Group heading="Recent Prompts">
                {historyItems.slice(0, 4).map(item => (
                  <Command.Item
                    key={item.id}
                    value={item.raw_prompt}
                    onSelect={() => run(() => navigate('/history'))}
                    className={`cmd-item ${darkMode ? 'cmd-item-dark' : 'cmd-item-light'}`}
                  >
                    <Clock className={`h-4 w-4 flex-shrink-0 opacity-40 ${darkMode ? 'text-slate-400' : 'text-slate-500'}`} />
                    <span className="flex-1 truncate text-[13px]">{item.raw_prompt}</span>
                  </Command.Item>
                ))}
              </Command.Group>
            )}
          </Command.List>

          {/* Footer */}
          <div className={`flex items-center gap-4 px-4 py-2.5 border-t text-[11px] ${
            darkMode ? 'border-white/06 text-slate-600' : 'border-slate-100 text-slate-400'
          }`}>
            <span><kbd className="font-mono">↑↓</kbd> navigate</span>
            <span><kbd className="font-mono">↵</kbd> select</span>
            <span><kbd className="font-mono">ESC</kbd> close</span>
            <span className="ml-auto flex items-center gap-1 opacity-50">
              <CommandIcon className="h-3 w-3" />K
            </span>
          </div>
        </Command>
      </div>
    </div>
  );
};

export default CommandPalette;
