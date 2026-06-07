import { colors, typography, radius, shadows, animations } from './src/lib/designTokens.ts';

/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      // ── Sourced from designTokens.ts (single source of truth) ──
      colors: {
        primary: colors.primary,
        secondary: colors.secondary,
      },
      fontFamily: typography.fontFamily,
      borderRadius: {
        '2xl': radius['2xl'],
        '3xl': radius['3xl'],
        '4xl': '2rem',
      },
      boxShadow: {
        glow: shadows.glow,
        'glow-lg': shadows['glow-lg'],
        card: shadows.card,
      },
      keyframes: animations.keyframes,
      animation: animations.animation,
      // ── Additional spacing ──────────────────────────────
      spacing: { 18: '4.5rem', 22: '5.5rem' },
    },
  },
  plugins: [],
};