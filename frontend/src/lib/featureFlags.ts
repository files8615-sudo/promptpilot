/**
 * STEP 4 — Feature Flag System
 * Supports: env flags, user flags, future remote flags.
 */
import { useAppStore } from '../store/appStore';

// ── Flag definitions ────────────────────────────────────

const FLAG_DEFAULTS = {
  // Core features
  ASYNC_JOBS: true,
  STREAMING_UI: true,
  COMMAND_PALETTE: true,
  DIFF_VIEWER: true,

  // Enterprise / premium
  TEAM_CACHE: false,
  ENTERPRISE_SSO: false,
  ADVANCED_ANALYTICS: false,
  AB_TESTING: true,

  // Experimental
  AI_REFINE: false,
  INLINE_EDITING: false,
  DATA_GRID: true,
  MARKDOWN_PREVIEW: true,

  // Web Worker offloading (progressive rollout — default OFF for safety)
  WORKER_DIFF: false,
  WORKER_GRID: false,

  // Local-first architecture (IndexedDB persistence + offline sync)
  LOCAL_FIRST: false,
} as const;

export type FeatureFlagName = keyof typeof FLAG_DEFAULTS;

// ── Resolution order: env → user → defaults ─────────────

function resolveFlag(name: FeatureFlagName): boolean {
  // 1. Check environment variable (VITE_FF_TEAM_CACHE=true)
  const envKey = `VITE_FF_${name}`;
  const envValue = (import.meta as any).env?.[envKey];
  if (envValue !== undefined) {
    return envValue === 'true' || envValue === '1';
  }

  // 2. Check user-level overrides (stored in localStorage for dev tools)
  try {
    const overrides = JSON.parse(localStorage.getItem('__ff_overrides') || '{}');
    if (name in overrides) {
      return Boolean(overrides[name]);
    }
  } catch { /* ignore parse errors */ }

  // 3. Check user plan — unlock features based on plan tier
  const plan = useAppStore.getState().userPlan;
  const planCode = (plan as any).plan_code ?? plan.plan?.toLowerCase() ?? 'free';

  // Starter: savings dashboard
  if (planCode === 'starter') {
    const starterFeatures: FeatureFlagName[] = ['ADVANCED_ANALYTICS'];
    if (starterFeatures.includes(name)) return true;
  }

  // Pro and above: full feature set
  if (plan.is_pro || ['pro', 'team', 'enterprise'].includes(planCode)) {
    const proFeatures: FeatureFlagName[] = ['TEAM_CACHE', 'ADVANCED_ANALYTICS', 'AI_REFINE'];
    if (proFeatures.includes(name)) return true;
  }

  // Team and above: team-specific features
  if (['team', 'enterprise'].includes(planCode)) {
    const teamFeatures: FeatureFlagName[] = ['TEAM_CACHE', 'ENTERPRISE_SSO'];
    if (teamFeatures.includes(name)) return true;
  }

  // 4. Fall back to defaults
  return FLAG_DEFAULTS[name];
}

// ── React hook ──────────────────────────────────────────

export function useFeatureFlag(name: FeatureFlagName): boolean {
  // Re-render when plan changes (pro unlock)
  useAppStore((s) => s.userPlan.is_pro);
  return resolveFlag(name);
}

// ── Imperative check (for non-React code) ───────────────

export function isFeatureEnabled(name: FeatureFlagName): boolean {
  return resolveFlag(name);
}

// ── Dev tools: override flags at runtime ────────────────

export function setFlagOverride(name: FeatureFlagName, value: boolean) {
  try {
    const overrides = JSON.parse(localStorage.getItem('__ff_overrides') || '{}');
    overrides[name] = value;
    localStorage.setItem('__ff_overrides', JSON.stringify(overrides));
  } catch { /* ignore */ }
}

export function clearFlagOverrides() {
  localStorage.removeItem('__ff_overrides');
}

export function getAllFlags(): Record<FeatureFlagName, boolean> {
  const result = {} as Record<FeatureFlagName, boolean>;
  for (const name of Object.keys(FLAG_DEFAULTS) as FeatureFlagName[]) {
    result[name] = resolveFlag(name);
  }
  return result;
}
