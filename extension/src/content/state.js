export const state = {
  floatingButton: null,
  inlinePanel: null,
  lastSelection: "",
  anchorRect: null,
  lastRange: null,
  latestOptimizedText: "",
  originalSelectedText: "",
  siteDisabled: false,
  globalDisabled: false,
  featureInlineDisabled: false,
  featureSuggestionDisabled: false,
  activeStreamSocket: null,
  streamCanceled: false,
  lastStreamEventId: -1,
  activeOptimizeRunId: 0,
  activeInputEl: null,
  suggestionBox: null,
  uiMode: "auto",
  suggestionDebounceTimer: null,
  suggestionRequestVersion: 0,
  
  cachedSuggestions: null,
  cachedSuggestionText: "",
  cachedSuggestionMode: "",
  cachedSuggestionTone: "",
  cachedSuggestionFormat: "",
  cachedUiRequirements: false,
  
  extensionContextInvalidated: false,
  forceUiRequirements: false,
  lastMousedownInsideExtension: false,

  // Complexity detection state (populated from backend analysis event)
  detectedComplexityLevel: null,    // "basic" | "intermediate" | "advanced" | "expert"
  detectedLevelBadge: "⚪",
  detectedLevelLabel: "",
  suggestedMode: null,              // what the system recommends the user switch to
  manualModeOverride: false,        // true when user manually picked a mode (disables auto-hints)

  // PromptPilot — new fields
  floatingCard: null,               // the glassmorphism floating card element
  _cardHideTimer: null,             // auto-hide timer for the floating card
  lastScoreResult: null,            // ScoreResult from scorer.js
  lastCostResult: null,             // CostEstimate from costing.js
  pendingPreset: null,              // rewrite preset requested by the user ("professional", "shorter", etc.)
};

// Example setters
export function setGlobalDisabled(val) { state.globalDisabled = val; }
export function setSiteDisabled(val) { state.siteDisabled = val; }
export function setExtensionContextInvalidated() { state.extensionContextInvalidated = true; }
