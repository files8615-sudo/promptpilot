/**
 * STEP 3 — Single Source of Truth Design Tokens
 * All visual values defined ONCE here.
 * Consumed by: tailwind.config.js, theme.js, components.
 */

// ── Color Palette ───────────────────────────────────────

export const colors = {
  primary: {
    50: '#eef2ff', 100: '#e0e7ff', 200: '#c7d2fe', 300: '#a5b4fc',
    400: '#818cf8', 500: '#6366f1', 600: '#4f46e5', 700: '#4338ca',
    800: '#3730a3', 900: '#312e81', 950: '#1e1b4b',
  },
  secondary: {
    50: '#f0fdfa', 100: '#ccfbf1', 200: '#99f6e4', 300: '#5eead4',
    400: '#2dd4bf', 500: '#14b8a6', 600: '#0d9488',
  },
  danger:  { 50: '#fef2f2', 100: '#fee2e2', 500: '#ef4444', 600: '#dc2626', 700: '#b91c1c' },
  success: { 50: '#f0fdf4', 100: '#dcfce7', 500: '#22c55e', 600: '#16a34a', 800: '#166534' },
  warning: { 50: '#fffbeb', 100: '#fef3c7', 500: '#f59e0b', 800: '#92400e' },
  neutral: {
    50: '#f8fafc', 100: '#f1f5f9', 200: '#e2e8f0', 300: '#cbd5e1',
    400: '#94a3b8', 500: '#64748b', 600: '#475569', 700: '#334155',
    800: '#1e293b', 900: '#0f172a', 950: '#020617',
  },
} as const;

// ── Typography ──────────────────────────────────────────

export const typography = {
  fontFamily: {
    sans: ['Inter', 'ui-sans-serif', 'system-ui', '-apple-system', 'sans-serif'],
    mono: ['JetBrains Mono', 'Fira Code', 'ui-monospace', 'monospace'],
  },
  fontSize: {
    xs: ['0.75rem', { lineHeight: '1rem' }],
    sm: ['0.875rem', { lineHeight: '1.25rem' }],
    base: ['1rem', { lineHeight: '1.5rem' }],
    lg: ['1.125rem', { lineHeight: '1.75rem' }],
    xl: ['1.25rem', { lineHeight: '1.75rem' }],
    '2xl': ['1.5rem', { lineHeight: '2rem' }],
    '3xl': ['1.875rem', { lineHeight: '2.25rem' }],
    '4xl': ['2.25rem', { lineHeight: '2.5rem' }],
  },
  fontWeight: { normal: '400', medium: '500', semibold: '600', bold: '700', extrabold: '800' },
} as const;

// ── Spacing ─────────────────────────────────────────────

export const spacing = {
  px: '1px', 0.5: '0.125rem', 1: '0.25rem', 1.5: '0.375rem',
  2: '0.5rem', 2.5: '0.625rem', 3: '0.75rem', 4: '1rem',
  5: '1.25rem', 6: '1.5rem', 8: '2rem', 10: '2.5rem',
  12: '3rem', 16: '4rem', 18: '4.5rem', 20: '5rem', 24: '6rem',
} as const;

// ── Border Radius ───────────────────────────────────────

export const radius = {
  sm: '0.375rem', md: '0.5rem', lg: '0.75rem',
  xl: '1rem', '2xl': '1.25rem', '3xl': '1.5rem', full: '9999px',
} as const;

// ── Shadows ─────────────────────────────────────────────

export const shadows = {
  sm: '0 1px 2px 0 rgb(0 0 0 / 0.05)',
  md: '0 4px 6px -1px rgb(0 0 0 / 0.1), 0 2px 4px -2px rgb(0 0 0 / 0.1)',
  lg: '0 10px 15px -3px rgb(0 0 0 / 0.1), 0 4px 6px -4px rgb(0 0 0 / 0.1)',
  xl: '0 20px 25px -5px rgb(0 0 0 / 0.1), 0 8px 10px -6px rgb(0 0 0 / 0.1)',
  glow: '0 0 20px rgba(99, 102, 241, 0.15)',
  'glow-lg': '0 0 40px rgba(99, 102, 241, 0.2)',
  card: '0 1px 3px 0 rgb(0 0 0 / 0.1), 0 1px 2px -1px rgb(0 0 0 / 0.1)',
} as const;

// ── Animations ──────────────────────────────────────────

export const animations = {
  keyframes: {
    'fade-in': { '0%': { opacity: '0', transform: 'translateY(4px)' }, '100%': { opacity: '1', transform: 'translateY(0)' } },
    'slide-up': { '0%': { opacity: '0', transform: 'translateY(12px)' }, '100%': { opacity: '1', transform: 'translateY(0)' } },
    shimmer: { '0%': { backgroundPosition: '-200% 0' }, '100%': { backgroundPosition: '200% 0' } },
    'pulse-glow': { '0%, 100%': { opacity: '1' }, '50%': { opacity: '0.6' } },
  },
  animation: {
    'fade-in': 'fade-in 0.2s ease-out',
    'slide-up': 'slide-up 0.3s ease-out',
    shimmer: 'shimmer 2s infinite linear',
    'pulse-glow': 'pulse-glow 2s ease-in-out infinite',
  },
} as const;

// ── Full token export (consumed by tailwind.config.js) ──

export const designTokens = { colors, typography, spacing, radius, shadows, animations } as const;
export default designTokens;
