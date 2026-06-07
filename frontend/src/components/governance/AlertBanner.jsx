import React from 'react';
import { AlertTriangle, AlertCircle, Info, X } from 'lucide-react';
import { SEVERITY } from '../../lib/alertEngine';

const CONFIG = {
  [SEVERITY.CRITICAL]: {
    bg: 'bg-red-950/60 border-red-500/50',
    icon: <AlertCircle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />,
    badge: 'bg-red-500/20 text-red-300 border border-red-500/30',
    text: 'text-red-300',
  },
  [SEVERITY.WARNING]: {
    bg: 'bg-amber-950/60 border-amber-500/40',
    icon: <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />,
    badge: 'bg-amber-500/20 text-amber-300 border border-amber-500/30',
    text: 'text-amber-300',
  },
  [SEVERITY.INFO]: {
    bg: 'bg-blue-950/50 border-blue-500/30',
    icon: <Info className="w-4 h-4 text-blue-400 shrink-0 mt-0.5" />,
    badge: 'bg-blue-500/20 text-blue-300 border border-blue-500/30',
    text: 'text-blue-300',
  },
};

export function AlertBanner({ alerts = [], onDismiss }) {
  if (!alerts.length) return null;

  return (
    <div className="space-y-2 mb-4">
      {alerts.map((alert) => {
        const cfg = CONFIG[alert.severity] || CONFIG[SEVERITY.INFO];
        return (
          <div
            key={alert.id}
            className={`flex items-start gap-3 px-4 py-3 rounded-xl border ${cfg.bg} backdrop-blur-sm animate-slide-down`}
          >
            {cfg.icon}
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <span className={`text-sm font-semibold ${cfg.text}`}>{alert.title}</span>
                <span className={`text-xs px-1.5 py-0.5 rounded-md ${cfg.badge}`}>
                  {alert.category}
                </span>
              </div>
              <p className="text-xs text-slate-400 mt-0.5 leading-relaxed">{alert.message}</p>
            </div>
            {onDismiss && (
              <button
                onClick={() => onDismiss(alert.id)}
                className="text-slate-500 hover:text-slate-300 transition-colors shrink-0"
              >
                <X className="w-4 h-4" />
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}
