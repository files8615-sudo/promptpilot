/**
 * ═══════════════════════════════════════════════════════════
 * STEP 1 — Core Type Definitions
 * Single source of truth for all data shapes in the app.
 * ═══════════════════════════════════════════════════════════
 */

// ── User & Auth ─────────────────────────────────────────

export interface User {
  id: string;
  email: string;
  username?: string;
  created_at?: string;
  app_metadata?: Record<string, unknown>;
  user_metadata?: Record<string, unknown>;
}

export interface AuthSession {
  access_token: string;
  refresh_token?: string;
  expires_at?: number;
  user: User;
}

export interface AuthHeaders {
  Authorization?: string;
  [key: string]: string | undefined;
}

// ── Subscription / Plan ─────────────────────────────────

export interface UserPlan {
  plan: 'Free' | 'Pro' | 'Enterprise';
  is_pro: boolean;
  quota_used: number;
  quota_limit: number;
}

// ── Prompt Analysis ─────────────────────────────────────

export interface Scorecard {
  name: string;
  total_score: number;
  summary: string;
  details?: Record<string, unknown>;
}

export interface PromptAnalysis {
  task_type: string;
  domain: string;
  tone: string;
  scorecards: Scorecard[];
  clarifying_questions: string[];
}

export interface AnalysisResult {
  id: number | string;
  raw_prompt: string;
  best_prompt: string;
  analysis: PromptAnalysis;
  created_at: string;
}

// ── History ─────────────────────────────────────────────

export interface HistoryItem {
  id: number | string;
  raw_prompt: string;
  best_prompt: string;
  analysis: PromptAnalysis;
  created_at: string;
}

// ── Saved Prompt (Library) ──────────────────────────────

export interface SavedPrompt {
  id: number;
  title: string;
  raw_prompt: string;
  best_prompt: string;
  created_at: string;
}

// ── Expert Prompt Template ──────────────────────────────

export interface ExpertPrompt {
  id: string;
  title: string;
  profession: string;
  prompt: string;
}

// ── Feedback ────────────────────────────────────────────

export interface FeedbackEntry {
  id: number;
  prompt: string;
  rating: number;
  comment: string;
  submitted_at: string;
}

// ── Analysis Form Data ──────────────────────────────────

export interface AnalysisFormData {
  raw_prompt: string;
  audience?: string;
  output_format?: string;
  tone?: string;
  domain?: string;
  constraints?: string[];
  context_notes?: string[];
  competitive_context?: string;
  channel_focus?: string;
  budget_resources?: string;
  differentiation?: string;
  enable_optimization?: boolean;
  model_provider?: string;
  workflow_profile?: string;
  deployment_mode?: string;
  traffic_type?: string;
}

// ── A/B Test ────────────────────────────────────────────

export interface ABTestVariant {
  name: string;
  prompt: string;
}

export interface ABTest {
  id: string;
  name: string;
  variants: ABTestVariant[];
  created_at: string;
  status: 'active' | 'completed' | 'paused';
}

// ── Async Job ───────────────────────────────────────────

export type JobStatus = 'queued' | 'running' | 'completed' | 'failed';

export interface AsyncJob {
  job_id: string;
  status: JobStatus;
  result?: AnalysisResult;
  error?: string;
  created_at: string;
}

// ── API Response Wrappers ───────────────────────────────

export interface ApiResponse<T> {
  data: T;
  error?: string;
  status: number;
}

export interface ApiError {
  message: string;
  status: number;
  code?: string;
}

// ── App Store State ─────────────────────────────────────

export interface AppState {
  // Dark Mode
  darkMode: boolean;
  toggleDarkMode: () => void;

  // Notification
  notification: string;
  setNotification: (msg: string) => void;
  clearNotification: () => void;

  // Analysis
  analysisResult: AnalysisResult | null;
  setAnalysisResult: (result: AnalysisResult | null) => void;

  // Form
  lastFormData: AnalysisFormData | null;
  setLastFormData: (data: AnalysisFormData) => void;

  // Loading / Error
  isLoading: boolean;
  setIsLoading: (v: boolean) => void;
  error: string | null;
  setError: (err: string | null) => void;

  // Selected Prompt
  selectedPrompt: string;
  setSelectedPrompt: (p: string) => void;

  // Auth Modal
  showAuthScreen: boolean;
  authMode: 'login' | 'register';
  setShowAuthScreen: (v: boolean) => void;
  setAuthMode: (mode: 'login' | 'register') => void;
  openAuth: (mode?: 'login' | 'register') => void;
  closeAuth: () => void;

  // Saved Prompts
  savedPrompts: SavedPrompt[];
  addSavedPrompt: (entry: SavedPrompt) => void;

  // History
  historyItems: HistoryItem[];
  setHistoryItems: (items: HistoryItem[]) => void;
  addHistoryEntry: (result: AnalysisResult) => void;
  clearHistory: () => void;

  // Feedbacks
  feedbacks: FeedbackEntry[];
  addFeedback: (entry: FeedbackEntry) => void;

  // Guest Counter
  guestPromptCount: number;
  incrementGuestCount: () => void;

  // User Plan
  userPlan: UserPlan;
  setUserPlan: (plan: UserPlan) => void;
  resetUserPlan: () => void;
}
