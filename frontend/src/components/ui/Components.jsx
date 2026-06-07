/**
 * Reusable UI components built on design tokens.
 * Button, Card, Badge, Input — all token-driven.
 */
import { tw, cx } from '../../lib/theme';
import { Loader2 } from 'lucide-react';

// ── Button ───────────────────────────────────────────────

export const Button = ({
  variant = 'primary',
  size = 'md',
  loading = false,
  disabled = false,
  icon: Icon,
  children,
  className = '',
  ...props
}) => {
  const sizeClass = size === 'sm' ? 'px-3 py-1.5 text-xs' : size === 'lg' ? 'px-6 py-3 text-base' : '';
  return (
    <button
      disabled={disabled || loading}
      className={cx(tw.btn.base, tw.btn[variant] || tw.btn.primary, sizeClass, className)}
      {...props}
    >
      {loading ? (
        <Loader2 className="h-4 w-4 animate-spin" />
      ) : Icon ? (
        <Icon className="h-4 w-4" />
      ) : null}
      {children}
    </button>
  );
};

// ── Card ─────────────────────────────────────────────────

export const Card = ({ darkMode = false, className = '', children, ...props }) => (
  <div
    className={cx(tw.card.base, darkMode ? tw.card.dark : tw.card.light, className)}
    {...props}
  >
    {children}
  </div>
);

// ── Badge ────────────────────────────────────────────────

export const Badge = ({ variant = 'neutral', children, className = '' }) => (
  <span className={cx(tw.badge.base, tw.badge[variant] || tw.badge.neutral, className)}>
    {children}
  </span>
);

// ── Input ────────────────────────────────────────────────

export const Input = ({ darkMode = false, className = '', ...props }) => (
  <input
    className={cx(tw.input.base, darkMode ? tw.input.dark : tw.input.light, className)}
    {...props}
  />
);

// ── Textarea ─────────────────────────────────────────────

export const Textarea = ({ darkMode = false, className = '', rows = 4, ...props }) => (
  <textarea
    rows={rows}
    className={cx(tw.input.base, 'resize-none', darkMode ? tw.input.dark : tw.input.light, className)}
    {...props}
  />
);

// ── Divider ──────────────────────────────────────────────

export const Divider = ({ label, darkMode = false }) => (
  <div className="relative my-4">
    <div className="absolute inset-0 flex items-center">
      <div className={`w-full border-t ${darkMode ? 'border-slate-700' : 'border-slate-200'}`} />
    </div>
    {label && (
      <div className="relative flex justify-center text-sm">
        <span className={`px-2 text-xs ${darkMode ? 'bg-slate-800 text-slate-400' : 'bg-white text-slate-500'}`}>
          {label}
        </span>
      </div>
    )}
  </div>
);

// ── Label ────────────────────────────────────────────────

export const Label = ({ children, darkMode = false, className = '', htmlFor }) => (
  <label
    htmlFor={htmlFor}
    className={cx(tw.label.base, darkMode ? tw.label.dark : tw.label.light, className)}
  >
    {children}
  </label>
);
