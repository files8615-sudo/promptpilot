export const API_BASE_URL = import.meta?.env?.VITE_API_BASE_URL || "http://127.0.0.1:8000";
export const WS_BASE_URL = API_BASE_URL.replace(/^http/, "ws");
export const SESSION_KEY = "pi_extension_session";
export const SITE_TOGGLE_KEY = "pi_disabled_hosts";
export const GLOBAL_TOGGLE_KEY = "pi_global_disabled";
export const FEATURE_INLINE_TOGGLE_KEY = "pi_feature_inline_disabled";
export const FEATURE_SUGGESTION_TOGGLE_KEY = "pi_feature_suggestion_disabled";
export const FORCE_UI_REQUIREMENTS_KEY = "pi_force_ui_requirements";
export const MIN_SELECTION = 3;
export const MIN_SUGGESTION_INPUT_LENGTH = 8;
export const SUGGESTION_DEBOUNCE_MS = 400;
export const DEFAULT_MODEL_PROVIDER = "groq";
export const DEFAULT_MODEL_NAME = "llama-3.1-8b-instant";

/** Host substrings for live suggestions; URL match patterns for injection live in scripts/copy-manifest.js */
export const MODEL_HOST_PATTERNS = [
  "chatgpt.com",
  "claude.ai",
  "gemini.google.com",
  "copilot.microsoft.com",
  "perplexity.ai",
  "poe.com",
  "character.ai",
  // PromptPilot new sites
  "grok.com",
  "x.com",           // Grok is embedded on x.com
  "deepseek.com",
  "chat.deepseek.com",
  "openrouter.ai",
];

export const UI_REQUIREMENTS_HEADER = "UI Requirements:";
export const UI_REQUIREMENTS_BLOCK = [
  UI_REQUIREMENTS_HEADER,
  "- Framework: React + Tailwind + shadcn/ui",
  "- Pages: Home, Category, Product Detail, Cart, Checkout",
  "- Design: Inspired by Amazon + Apple (clean + conversion-focused)",
  "- Grid: 12-column responsive system",
  "- Mobile-first (375px -> 1440px)",
  "- Performance: LCP < 2.5s"
].join("\n");

export const UI_CONTEXT_PATTERNS = [
  /\bwebsite\b/i,
  /\bweb app\b/i,
  /\becommerce\b/i,
  /\bonline store\b/i,
  /\blanding page\b/i,
  /\bproduct page\b/i,
  /\bcheckout\b/i,
  /\bui\b/i,
  /\bux\b/i
];
