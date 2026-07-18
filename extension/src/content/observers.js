import { state } from "./state";
import { isPromptInputElement } from "./utils";
import { cleanupFloatingButton, cleanupPanel, cleanupSuggestionBox, createSuggestionBox, queueLiveSuggestions, cleanupFloatingCard } from "./ui";
import { MODEL_HOST_PATTERNS } from "./config";

function isModelPage() {
  const host = window.location.hostname.toLowerCase();
  return MODEL_HOST_PATTERNS.some((pattern) => host.includes(pattern));
}

function isLikelyNeedsOptimization(text) {
  const value = String(text || "").trim();
  if (value.length >= 120) return true;
  const vagueSignals = ["make it better", "improve this", "help me", "write something", "good prompt", "not sure", "whatever"];
  const hasVagueSignal = vagueSignals.some((phrase) => value.toLowerCase().includes(phrase));
  const hasQuestionMark = value.includes("?");
  return hasVagueSignal || (hasQuestionMark && value.length >= 60);
}

export function setupObservers({ onSelectionChange, onOptimizeShortcut: _onOptimizeShortcut, cancelActiveStream, onPromptInput, interceptSubmitForPii }) {
  const onMouseUp = () => setTimeout(onSelectionChange, 0);
  const onKeyUp = (event) => {
    if (event.key === "Escape") {
      cancelActiveStream();
      cleanupFloatingButton();
      cleanupPanel();
      cleanupFloatingCard();
      return;
    }
    setTimeout(onSelectionChange, 0);
  };
  const onKeyDown = (event) => {
    if (event.key === "Escape") {
      cancelActiveStream();
      cleanupFloatingButton();
      cleanupPanel();
      cleanupFloatingCard();
    }
    // PII intercept: Enter (without shift) in a prompt input
    if (event.key === "Enter" && !event.shiftKey && interceptSubmitForPii && isModelPage()) {
      const target = event.target;
      if (!isPromptInputElement(target)) return;
      const text = (target.value || target.textContent || "").trim();
      if (!text || text.length < 5) return;
      // Run async PII check; if blocked, prevent default
      event.preventDefault();
      event.stopPropagation();
      interceptSubmitForPii(text).then((blocked) => {
        if (!blocked) {
          // Re-dispatch Enter to native input
          target.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", keyCode: 13, bubbles: true, cancelable: true }));
        }
      });
    }
  };
  const onScroll = () => {
    cleanupFloatingButton();
    cleanupSuggestionBox();
    cleanupFloatingCard();
  };
  const onMouseDown = (event) => {
    if (state.lastMousedownInsideExtension) {
      state.lastMousedownInsideExtension = false;
      return;
    }
    const target = event.target;
    const shadowHost = document.getElementById("prompt-intelligence-root");
    if (shadowHost && (shadowHost === target || shadowHost.contains(target))) {
      return;
    }
    if (state.floatingButton && target !== state.floatingButton && !state.floatingButton.contains(target) && state.inlinePanel && !state.inlinePanel.contains(target)) {
      cleanupFloatingButton();
    }
    if (state.suggestionBox && target !== state.suggestionBox && !state.suggestionBox.contains(target) && target !== state.activeInputEl) {
      cleanupSuggestionBox();
    }
  };
  const onFocusIn = (event) => {
    if (state.globalDisabled || state.siteDisabled || state.featureSuggestionDisabled || !isModelPage()) return;
    const target = event.target;
    if (!isPromptInputElement(target)) return;
    state.activeInputEl = target;
    createSuggestionBox(target);
  };
  const onClick = (event) => {
    if (state.globalDisabled || state.siteDisabled || state.featureSuggestionDisabled || !isModelPage()) return;
    const richEl = event.target.closest?.("rich-textarea");
    if (!richEl) return;
    const timer = setTimeout(() => {
      const root = richEl.shadowRoot || richEl;
      const inner = root.querySelector("p[contenteditable], [contenteditable='true']");
      const editable = inner || (richEl.isContentEditable ? richEl : null);
      if (!editable) return;
      state.activeInputEl = editable;
      if (!state.suggestionBox) createSuggestionBox(editable);
    }, 80);
    return timer;
  };
  const onInput = (event) => {
    if (state.globalDisabled || state.siteDisabled || state.featureSuggestionDisabled || !isModelPage()) return;
    const target = event.target;
    if (!isPromptInputElement(target)) return;
    state.activeInputEl = target;
    const text = (target.value || target.textContent || "").trim();

    // PromptPilot: trigger floating card scoring
    if (onPromptInput) onPromptInput(text, target);

    if (isLikelyNeedsOptimization(text) && !state.suggestionBox) {
      createSuggestionBox(target);
    }
    if (state.suggestionBox) {
      queueLiveSuggestions(target);
    }
  };
  const onFocusOut = (event) => {
    const nextTarget = event.relatedTarget;
    const shadowHost = document.getElementById("prompt-intelligence-root");
    if (shadowHost && nextTarget && (shadowHost === nextTarget || shadowHost.contains(nextTarget))) {
      return;
    }
    if (state.suggestionBox && nextTarget && state.suggestionBox.contains(nextTarget)) return;
    const timer = setTimeout(() => {
      const active = document.activeElement;
      if (shadowHost && active === shadowHost) return;
      if (state.activeInputEl && active === state.activeInputEl) return;
      if (state.suggestionBox && (active === state.suggestionBox || state.suggestionBox.contains(active))) return;
      if (active === document.body && state.suggestionBox) return;
      cleanupSuggestionBox();
    }, 150);
    return timer;
  };

  document.addEventListener("mouseup", onMouseUp);

  document.addEventListener("keyup", onKeyUp);
  document.addEventListener("keydown", onKeyDown);
  document.addEventListener("scroll", onScroll);
  document.addEventListener("mousedown", onMouseDown);
  document.addEventListener("focusin", onFocusIn, true); // capture=true to catch shadow-DOM events on Gemini
  document.addEventListener("click", onClick);
  document.addEventListener("input", onInput);
  document.addEventListener("focusout", onFocusOut);

  return () => {
    document.removeEventListener("mouseup", onMouseUp);
    document.removeEventListener("keyup", onKeyUp);
    document.removeEventListener("keydown", onKeyDown);
    document.removeEventListener("scroll", onScroll);
    document.removeEventListener("mousedown", onMouseDown);
    document.removeEventListener("focusin", onFocusIn, true);
    document.removeEventListener("click", onClick);
    document.removeEventListener("input", onInput);
    document.removeEventListener("focusout", onFocusOut);
  };
}
