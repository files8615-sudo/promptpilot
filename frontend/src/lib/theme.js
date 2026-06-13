/**
 * STEP 5 — Design System Tokens
 * Centralized design tokens for the entire application.
 * Import this in components instead of hardcoding Tailwind classes.
 */

export const tokens = {
  // ── Colors ────────────────────────────────────────────
  colors: {
    primary: {
      50: '#eef2ff',
      100: '#e0e7ff',
      200: '#c7d2fe',
      300: '#a5b4fc',
      400: '#818cf8',
      500: '#6366f1',
      600: '#4f46e5',
      700: '#4338ca',
      800: '#3730a3',
      900: '#312e81',
      950: '#1e1b4b',
    },
    secondary: {
      50: '#f0fdfa',
      100: '#ccfbf1',
      400: '#2dd4bf',
      500: '#14b8a6',
      600: '#0d9488',
    },
    danger: {
      50: '#fef2f2',
      100: '#fee2e2',
      500: '#ef4444',
      600: '#dc2626',
      700: '#b91c1c',
    },
    success: {
      50: '#f0fdf4',
      100: '#dcfce7',
      500: '#22c55e',
      600: '#16a34a',
      800: '#166534',
    },
    warning: {
      50: '#fffbeb',
      100: '#fef3c7',
      500: '#f59e0b',
      800: '#92400e',
    },
    neutral: {
      50: '#f8fafc',
      100: '#f1f5f9',
      200: '#e2e8f0',
      300: '#cbd5e1',
      400: '#94a3b8',
      500: '#64748b',
      600: '#475569',
      700: '#334155',
      800: '#1e293b',
      900: '#0f172a',
      950: '#020617',
    },
  },

  // ── Typography ────────────────────────────────────────
  fontSize: {
    xs: '0.75rem',    // 12px
    sm: '0.875rem',   // 14px
    base: '1rem',     // 16px
    lg: '1.125rem',   // 18px
    xl: '1.25rem',    // 20px
    '2xl': '1.5rem',  // 24px
    '3xl': '1.875rem',// 30px
    '4xl': '2.25rem', // 36px
    '5xl': '3rem',    // 48px
  },

  fontWeight: {
    normal: '400',
    medium: '500',
    semibold: '600',
    bold: '700',
    extrabold: '800',
    black: '900',
  },

  // ── Spacing ───────────────────────────────────────────
  spacing: {
    xs: '0.25rem',  // 4px
    sm: '0.5rem',   // 8px
    md: '0.75rem',  // 12px
    lg: '1rem',     // 16px
    xl: '1.5rem',   // 24px
    '2xl': '2rem',  // 32px
    '3xl': '3rem',  // 48px
  },

  // ── Border Radius ─────────────────────────────────────
  radius: {
    sm: '0.375rem',  // 6px
    md: '0.5rem',    // 8px
    lg: '0.75rem',   // 12px
    xl: '1rem',      // 16px
    '2xl': '1.25rem',// 20px
    '3xl': '1.5rem', // 24px
    full: '9999px',
  },

  // ── Shadows ───────────────────────────────────────────
  shadow: {
    sm: '0 1px 2px 0 rgb(0 0 0 / 0.05)',
    md: '0 4px 6px -1px rgb(0 0 0 / 0.1), 0 2px 4px -2px rgb(0 0 0 / 0.1)',
    lg: '0 10px 15px -3px rgb(0 0 0 / 0.1), 0 4px 6px -4px rgb(0 0 0 / 0.1)',
    xl: '0 20px 25px -5px rgb(0 0 0 / 0.1), 0 8px 10px -6px rgb(0 0 0 / 0.1)',
    glow: '0 0 20px rgba(99, 102, 241, 0.15)',
  },
};

// ── Tailwind class recipes (token-based) ────────────────

export const tw = {
  // Buttons
  btn: {
    base: 'inline-flex items-center justify-center gap-2 font-semibold transition-all duration-200 active:scale-95 disabled:opacity-50 disabled:cursor-not-allowed',
    primary: 'rounded-xl bg-gradient-to-r from-indigo-600 to-blue-600 px-5 py-2.5 text-sm text-white shadow-md hover:from-indigo-500 hover:to-blue-500 hover:shadow-lg',
    secondary: 'rounded-xl border border-slate-200 bg-white px-5 py-2.5 text-sm text-slate-700 shadow-sm hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700',
    ghost: 'rounded-xl px-4 py-2 text-sm text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800',
    danger: 'rounded-xl bg-red-600 px-5 py-2.5 text-sm text-white shadow-md hover:bg-red-500',
    icon: 'rounded-lg p-2 hover:bg-slate-100 dark:hover:bg-slate-800 transition-all duration-200',
    pill: 'rounded-full px-4 py-2 text-xs font-semibold',
  },

  // Cards
  card: {
    base: 'rounded-2xl border p-6 shadow-sm transition-all',
    light: 'border-slate-200 bg-white hover:shadow-md',
    dark: 'border-slate-700 bg-slate-800 hover:shadow-xl',
    auto: 'border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-800',
  },

  // Badges
  badge: {
    base: 'inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold',
    primary: 'bg-indigo-100 text-indigo-700 dark:bg-indigo-900/30 dark:text-indigo-300',
    success: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300',
    warning: 'bg-amber-100 text-amber-700 dark:bg-amber-900/30 dark:text-amber-300',
    danger: 'bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-300',
    neutral: 'bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-300',
  },

  // Inputs
  input: {
    base: 'w-full rounded-xl border px-4 py-3 text-sm outline-none transition-all focus:ring-2 focus:ring-indigo-500 focus:border-transparent',
    light: 'border-slate-200 bg-white text-slate-900 placeholder:text-slate-400',
    dark: 'border-slate-600 bg-slate-700 text-white placeholder:text-slate-400',
    auto: 'border-slate-200 bg-white text-slate-900 placeholder:text-slate-400 dark:border-slate-600 dark:bg-slate-700 dark:text-white',
  },

  // Labels
  label: {
    base: 'text-xs font-semibold uppercase tracking-[0.18em]',
    light: 'text-slate-500',
    dark: 'text-slate-400',
  },

  // Sections
  section: {
    title: 'text-lg font-semibold',
    subtitle: 'text-sm',
  },
};

/**
 * Helper to combine token classes based on dark mode.
 * Usage: cx(tw.card.base, darkMode ? tw.card.dark : tw.card.light)
 */
export function cx(...classes) {
  return classes.filter(Boolean).join(' ');
}
