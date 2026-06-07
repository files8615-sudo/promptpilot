import { state, setSiteDisabled } from "./state";
import { getDisabledHosts, setDisabledHosts, getBooleanSetting, getForceUiRequirementsPreference, requestOptimizationStream, fallbackRequestOptimization, userFacingOptimizationError } from "./api";
import { 
  createFloatingButton, createPanel, renderPartial, startThinkingAnimation, 
  showContextInvalidatedMessage, cleanupFloatingButton, cleanupPanel, 
  renderQuotaExceeded, updateLevelBadge, renderSmartSuggestion, renderModeCompliance, renderExpertQualityMeter, renderDiagnostics
} from "./ui";
import { setupObservers } from "./observers";
import { getSelectionText, getTargetInputElement, setInputValue } from "./utils";
import { GLOBAL_TOGGLE_KEY, FEATURE_INLINE_TOGGLE_KEY, FEATURE_SUGGESTION_TOGGLE_KEY, SITE_TOGGLE_KEY, FORCE_UI_REQUIREMENTS_KEY } from "./config";
import { onStorageChanged } from "../browser";

let cleanupObservers = null;
let cleanupStorageListener = null;
let cleanupRegistered = false;

function runContentScriptCleanup() {
  if (cleanupObservers) {
    cleanupObservers();
    cleanupObservers = null;
  }
  if (cleanupStorageListener) {
    cleanupStorageListener();
    cleanupStorageListener = null;
  }
}

async function initializeSiteState() {
  const hosts = await getDisabledHosts();
  setSiteDisabled(hosts.includes(window.location.host));
  state.globalDisabled = await getBooleanSetting(GLOBAL_TOGGLE_KEY);
  state.featureInlineDisabled = await getBooleanSetting(FEATURE_INLINE_TOGGLE_KEY);
  state.featureSuggestionDisabled = await getBooleanSetting(FEATURE_SUGGESTION_TOGGLE_KEY);
  state.forceUiRequirements = await getForceUiRequirementsPreference();

  cleanupStorageListener = onStorageChanged((changes, area) => {
    if (area === "local") {
      if (changes[SITE_TOGGLE_KEY]) {
        setSiteDisabled((changes[SITE_TOGGLE_KEY].newValue || []).includes(window.location.host));
      }
      if (changes[GLOBAL_TOGGLE_KEY]) state.globalDisabled = Boolean(changes[GLOBAL_TOGGLE_KEY].newValue);
      if (changes[FEATURE_INLINE_TOGGLE_KEY]) state.featureInlineDisabled = Boolean(changes[FEATURE_INLINE_TOGGLE_KEY].newValue);
      if (changes[FEATURE_SUGGESTION_TOGGLE_KEY]) state.featureSuggestionDisabled = Boolean(changes[FEATURE_SUGGESTION_TOGGLE_KEY].newValue);
      if (changes[FORCE_UI_REQUIREMENTS_KEY]) state.forceUiRequirements = Boolean(changes[FORCE_UI_REQUIREMENTS_KEY].newValue);
    }
  });
}


async function toggleSiteEnabled() {
  const host = window.location.host;
  const hosts = await getDisabledHosts();
  const alreadyDisabled = hosts.includes(host);
  const next = alreadyDisabled ? hosts.filter((item) => item !== host) : [...hosts, host];
  await setDisabledHosts(next);
  setSiteDisabled(!alreadyDisabled);
  if (state.siteDisabled) { cleanupFloatingButton(); cleanupPanel(); }
  return !state.siteDisabled;
}

function cancelActiveStream() {
  state.streamCanceled = true;
  state.lastStreamEventId = -1;
  if (state.activeStreamSocket) {
    try { state.activeStreamSocket.close(); } catch { /* ignore */ }
    state.activeStreamSocket = null;
  }
}

function autoFillOptimizedPrompt() {
  if (!state.latestOptimizedText || !state.inlinePanel) return;
  const targetInput = getTargetInputElement();
  if (targetInput) setInputValue(targetInput, state.latestOptimizedText);
}

function replaceSelectionText() {
  if (!state.lastRange || !state.latestOptimizedText) return;
  const range = state.lastRange.cloneRange();
  range.deleteContents();
  range.insertNode(document.createTextNode(state.latestOptimizedText));
  cleanupPanel();
  cleanupFloatingButton();
}

async function onOptimizeClick(forceRefresh = false) {
  if (state.extensionContextInvalidated) return showContextInvalidatedMessage();
  if (state.globalDisabled || state.siteDisabled || state.featureInlineDisabled) return;
  if (!state.lastSelection || !state.anchorRect) return;
  
  cancelActiveStream();
  const runId = (state.activeOptimizeRunId || 0) + 1;
  state.activeOptimizeRunId = runId;
  const panel = createPanel(state.anchorRect, cancelActiveStream, async () => {
    const enabled = await toggleSiteEnabled();
    const btn = panel.querySelector(".pi-toggle-site-btn");
    if (btn) btn.textContent = enabled ? "Disable Site" : "Enable Site";
  }, (fr) => onOptimizeClick(Boolean(fr)), replaceSelectionText, (newMode) => {
    // Mode switcher callback from the panel mode selector
    state.uiMode = newMode;
    onOptimizeClick(true); // Re-trigger with new mode ALWAYS forces fresh pass
  });

  const contentEl = panel.querySelector(".pi-inline-content");
  state.latestOptimizedText = "";
  state.originalSelectedText = state.lastSelection;
  state.streamCanceled = false;
  state.lastStreamEventId = -1;

  const stopThinking = startThinkingAnimation(contentEl);
  let hasFirstChunk = false;

  try {
    const streamResult = await requestOptimizationStream(state.lastSelection, (delta) => {
      if (runId !== state.activeOptimizeRunId) return;
      if (!hasFirstChunk) { stopThinking(); hasFirstChunk = true; }
      state.latestOptimizedText += delta;
      renderPartial(contentEl, state.latestOptimizedText, true);
    }, (analysis) => {
      if (runId !== state.activeOptimizeRunId) return;
      // 1. Update Badge
      updateLevelBadge(panel, analysis);

      // 2. Handle Smart Suggestion
      renderSmartSuggestion(panel, analysis, state.uiMode, (targetMode) => {
        state.uiMode = targetMode;
        onOptimizeClick(true);
      });
      if (analysis.modeCompliance) {
        renderExpertQualityMeter(panel, analysis.modeCompliance);
        renderModeCompliance(panel, analysis.modeCompliance);
      }
      renderDiagnostics(panel, {
        predictabilityReport: analysis.predictabilityReport,
        compressionReport: analysis.compressionReport,
      });
    }, forceRefresh);
    if (streamResult) {
      renderDiagnostics(panel, {
        predictabilityReport: streamResult.predictabilityReport,
        compressionReport: streamResult.compressionReport,
        debuggerReport: streamResult.debuggerReport,
      });
    }
    if (runId !== state.activeOptimizeRunId) return;
    if (!state.latestOptimizedText) {
      const fallback = await fallbackRequestOptimization(state.lastSelection, forceRefresh);
      if (runId !== state.activeOptimizeRunId) return;
      state.latestOptimizedText = fallback.bestPrompt || "";
      if (fallback.analysis) updateLevelBadge(panel, {
        complexity: fallback.analysis.complexity_level,
        levelBadge: fallback.analysis.level_badge,
        levelLabel: fallback.analysis.level_label,
        suggestedMode: fallback.analysis.suggested_mode
      });
      if (fallback.mode_compliance) {
        renderExpertQualityMeter(panel, fallback.mode_compliance);
        renderModeCompliance(panel, fallback.mode_compliance);
      }
      renderDiagnostics(panel, {
        predictabilityReport: fallback.predictability_report,
        compressionReport: fallback.compression_report,
        debuggerReport: fallback.debugger_report,
      });
      stopThinking();
      contentEl.textContent = state.latestOptimizedText || "No optimized prompt returned.";
    } else {
      renderPartial(contentEl, state.latestOptimizedText, false);
    }
  } catch (error) {
    if (runId !== state.activeOptimizeRunId) return;
    stopThinking();
    if (state.streamCanceled) return;
    // If quota was exceeded, show the upgrade UI immediately — don't try fallback
    if (error.isQuotaExceeded) {
      renderQuotaExceeded(panel);
      return;
    }
    try {
      const fallback = await fallbackRequestOptimization(state.lastSelection);
      if (runId !== state.activeOptimizeRunId) return;
      state.latestOptimizedText = fallback.bestPrompt || "";
      if (fallback.analysis) updateLevelBadge(panel, {
        complexity: fallback.analysis.complexity_level,
        levelBadge: fallback.analysis.level_badge,
        levelLabel: fallback.analysis.level_label,
        suggestedMode: fallback.analysis.suggested_mode
      });
      if (fallback.mode_compliance) {
        renderExpertQualityMeter(panel, fallback.mode_compliance);
        renderModeCompliance(panel, fallback.mode_compliance);
      }
      renderDiagnostics(panel, {
        predictabilityReport: fallback.predictability_report,
        compressionReport: fallback.compression_report,
        debuggerReport: fallback.debugger_report,
      });
      contentEl.textContent = state.latestOptimizedText || "No optimized prompt returned.";
    } catch (err) {
      if (err.isQuotaExceeded) {
        renderQuotaExceeded(panel);
        return;
      }
      contentEl.textContent = userFacingOptimizationError(err);
    }
  }

  const activateBtns = [".pi-replace-btn", ".pi-autofill-btn", ".pi-copy-btn"];
  activateBtns.forEach(c => { const btn = panel.querySelector(c); if (btn) btn.disabled = !state.latestOptimizedText; });
  const cancelBtn = panel.querySelector(".pi-cancel-btn");
  if (cancelBtn) cancelBtn.disabled = true;
  
  const copyBtn = panel.querySelector(".pi-copy-btn");
  if (copyBtn) copyBtn.addEventListener('click', () => navigator.clipboard.writeText(state.latestOptimizedText));
  
  const autofillBtn = panel.querySelector(".pi-autofill-btn");
  if (autofillBtn) autofillBtn.addEventListener('click', autoFillOptimizedPrompt);
}

function handleSelectionChange() {
  if (state.globalDisabled || state.siteDisabled || state.featureInlineDisabled) return;
  const { text, rect, range } = getSelectionText();
  if (!text || !rect) { cleanupFloatingButton(); return; }
  state.lastSelection = text;
  state.anchorRect = rect;
  state.lastRange = range;
  createFloatingButton(rect, onOptimizeClick);
}

function optimizeCurrentSelectionFromShortcut() {
  if (state.extensionContextInvalidated) return showContextInvalidatedMessage();
  if (state.globalDisabled || state.siteDisabled || state.featureInlineDisabled) return;
  const { text, rect, range } = getSelectionText();
  if (!text || !rect) return;
  state.lastSelection = text;
  state.anchorRect = rect;
  state.lastRange = range;
  onOptimizeClick();
}

cleanupObservers = setupObservers({
  onSelectionChange: handleSelectionChange,
  onOptimizeShortcut: optimizeCurrentSelectionFromShortcut,
  cancelActiveStream
});

// Listen for shortcut trigger from background.js commands API
if (typeof chrome !== "undefined" && chrome.runtime?.onMessage) {
  chrome.runtime.onMessage.addListener((message, sender) => {
    // Security check: verify sender ID
    if (typeof chrome !== 'undefined' && chrome.runtime?.id && sender?.id !== chrome.runtime.id) {
      return;
    }
    if (message?.type === "trigger-optimize") {
      optimizeCurrentSelectionFromShortcut();
    }
  });
}

if (!cleanupRegistered) {
  cleanupRegistered = true;
  window.addEventListener("pagehide", runContentScriptCleanup, { once: true });
  window.addEventListener("beforeunload", runContentScriptCleanup, { once: true });
}

initializeSiteState().catch(() => setSiteDisabled(false));
