import { create } from 'zustand';
import type { z } from 'zod';
import { secureStorage } from '../lib/secureStorage';
import { normalizeHistoryItem, AnalysisResultSchema, UserPlanSchema } from '../lib/schemas';

export type AnalysisResult = z.infer<typeof AnalysisResultSchema>;
export type UserPlan = z.infer<typeof UserPlanSchema>;
export type PromptAnalysis = AnalysisResult['analysis'];

export type HistoryItem = {
  id: number | string;
  raw_prompt: string;
  best_prompt: string;
  analysis: PromptAnalysis;
  created_at: string;
};

export type SavedPrompt = {
  id: number | string;
  title: string;
  raw_prompt: string;
  best_prompt: string;
  created_at: string;
};

export type FeedbackEntry = {
  id: number | string;
  prompt: string;
  rating: number;
  comment: string;
  submitted_at: string;
};

export type AnalyzeFormData = {
  raw_prompt: string;
  audience: string;
  output_format: string;
  tone: string;
  domain: string;
  constraints: string[];
  context_notes: string[];
  competitive_context: string;
  channel_focus: string;
  budget_resources: string;
  differentiation: string;
  enable_optimization: boolean;
  model_provider: string;
  workflow_profile: string;
  deployment_mode: string;
  traffic_type: string;
};

export type AppState = {
  darkMode: boolean;
  toggleDarkMode: () => void;
  notification: string;
  setNotification: (message: string) => void;
  clearNotification: () => void;
  analysisResult: AnalysisResult | null;
  setAnalysisResult: (result: AnalysisResult | null) => void;
  lastFormData: AnalyzeFormData | null;
  setLastFormData: (data: AnalyzeFormData | null) => void;
  isLoading: boolean;
  setIsLoading: (value: boolean) => void;
  error: string | null;
  setError: (error: string | null) => void;
  selectedPrompt: string;
  setSelectedPrompt: (prompt: string) => void;
  showAuthScreen: boolean;
  authMode: 'login' | 'register';
  setShowAuthScreen: (value: boolean) => void;
  setAuthMode: (mode: 'login' | 'register') => void;
  openAuth: (mode?: 'login' | 'register') => void;
  closeAuth: () => void;
  savedPrompts: SavedPrompt[];
  addSavedPrompt: (entry: SavedPrompt) => void;
  historyItems: HistoryItem[];
  setHistoryItems: (items: HistoryItem[]) => void;
  addHistoryEntry: (result: AnalysisResult | null) => void;
  clearHistory: () => void;
  feedbacks: FeedbackEntry[];
  addFeedback: (entry: FeedbackEntry) => void;
  guestPromptCount: number;
  incrementGuestCount: () => void;
  userPlan: UserPlan;
  setUserPlan: (plan: UserPlan) => void;
  resetUserPlan: () => void;
};

const DEFAULT_USER_PLAN: UserPlan = {
  plan: 'Free',
  is_pro: false,
  quota_used: 0,
  quota_limit: 50,   // matches FREE plan: 50 msgs/month
};

const loadJSON = <T>(key: string, fallback: T): T => {
  try {
    const raw = secureStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
};

const loadNumber = (key: string, fallback: number): number => {
  const raw = secureStorage.getItem(key);
  if (raw === null) {
    return fallback;
  }

  const parsed = Number(raw);
  return Number.isFinite(parsed) ? parsed : fallback;
};

const persistJSON = <T>(key: string, value: T) => {
  secureStorage.setItem(key, JSON.stringify(value));
};

const normalizeStoredHistoryItems = (items: HistoryItem[]): HistoryItem[] =>
  items.map((item) => normalizeHistoryItem(item));

export const useAppStore = create<AppState>((set, get) => ({
  darkMode: (() => {
    // Initialise from localStorage on first load
    const stored = localStorage.getItem('darkMode');
    const initial = stored === 'true';
    if (initial) document.documentElement.classList.add('dark');
    else document.documentElement.classList.remove('dark');
    return initial;
  })(),
  toggleDarkMode: () =>
    set((state) => {
      const next = !state.darkMode;
      if (next) document.documentElement.classList.add('dark');
      else document.documentElement.classList.remove('dark');
      localStorage.setItem('darkMode', String(next));
      return { darkMode: next };
    }),

  notification: '',
  setNotification: (message) => set({ notification: message }),
  clearNotification: () => set({ notification: '' }),

  analysisResult: null,
  setAnalysisResult: (result) => set({ analysisResult: result }),

  lastFormData: null,
  setLastFormData: (data) => set({ lastFormData: data }),

  isLoading: false,
  setIsLoading: (value) => set({ isLoading: value }),
  error: null,
  setError: (error) => set({ error }),

  selectedPrompt: '',
  setSelectedPrompt: (prompt) => set({ selectedPrompt: prompt }),

  showAuthScreen: false,
  authMode: 'login',
  setShowAuthScreen: (value) => set({ showAuthScreen: value }),
  setAuthMode: (mode) => set({ authMode: mode }),
  openAuth: (mode = 'login') => set({ showAuthScreen: true, authMode: mode }),
  closeAuth: () => set({ showAuthScreen: false }),

  savedPrompts: loadJSON<SavedPrompt[]>('savedPrompts', []),
  addSavedPrompt: (entry) =>
    set((state) => {
      const updated = [entry, ...state.savedPrompts];
      persistJSON('savedPrompts', updated);
      return { savedPrompts: updated };
    }),

  historyItems: normalizeStoredHistoryItems(loadJSON<HistoryItem[]>('historyItems', [])),
  setHistoryItems: (items) => {
    const normalizedItems = normalizeStoredHistoryItems(items);
    persistJSON('historyItems', normalizedItems);
    set({ historyItems: normalizedItems });
  },
  addHistoryEntry: (result) => {
    if (!result) {
      return;
    }

    const entry: HistoryItem = normalizeHistoryItem(result);
    const updated = [entry, ...get().historyItems];
    persistJSON('historyItems', updated);
    set({ historyItems: updated });
  },
  clearHistory: () => {
    secureStorage.removeItem('historyItems');
    set({ historyItems: [] });
  },

  feedbacks: loadJSON<FeedbackEntry[]>('feedbacks', []),
  addFeedback: (entry) =>
    set((state) => {
      const updated = [entry, ...state.feedbacks];
      persistJSON('feedbacks', updated);
      return { feedbacks: updated };
    }),

  guestPromptCount: loadNumber('guestPromptCount', 0),
  incrementGuestCount: () =>
    set((state) => {
      const next = state.guestPromptCount + 1;
      secureStorage.setItem('guestPromptCount', String(next));
      return { guestPromptCount: next };
    }),

  userPlan: DEFAULT_USER_PLAN,
  setUserPlan: (plan) => set({ userPlan: plan }),
  resetUserPlan: () => set({ userPlan: DEFAULT_USER_PLAN }),
}));