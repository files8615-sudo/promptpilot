import { UI_REQUIREMENTS_HEADER, UI_REQUIREMENTS_BLOCK, UI_CONTEXT_PATTERNS } from "./config";
import { state } from "./state";

export function isContextInvalidatedMessage(message) {
  return String(message || "").toLowerCase().includes("context invalidated");
}

export function escapeHtml(text) {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

export function hasUiRequirementsBlock(promptText) {
  return String(promptText || "").toLowerCase().includes(UI_REQUIREMENTS_HEADER.toLowerCase());
}

export function isUiContextPrompt(promptText) {
  return UI_CONTEXT_PATTERNS.some((pattern) => pattern.test(promptText || ""));
}

export function maybeInjectUiRequirements(promptText, forceUi = false) {
  const source = String(promptText || "").trim();
  if (!source) return source;
  if (hasUiRequirementsBlock(source)) return source;
  if (!forceUi && !isUiContextPrompt(source)) return source;
  return `${source}\n\n${UI_REQUIREMENTS_BLOCK}`;
}

export function getSelectionText() {
  const selected = window.getSelection();
  const text = selected ? selected.toString().trim() : "";
  if (!selected || selected.rangeCount === 0 || text.length < 3) {
    return { text: "", rect: null, range: null };
  }
  const range = selected.getRangeAt(0);
  const rect = range.getBoundingClientRect();
  if (!rect || (rect.width === 0 && rect.height === 0)) {
    return { text: "", rect: null, range: null };
  }
  return { text, rect, range: range.cloneRange() };
}

export function setInputValue(target, value) {
  if (!target) return;
  if (target.tagName === "TEXTAREA" || target.tagName === "INPUT") {
    target.focus();
    // Use native setter to bypass React's synthetic event system
    const nativeInputValueSetter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value") ||
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value");
    if (nativeInputValueSetter && nativeInputValueSetter.set) {
      nativeInputValueSetter.set.call(target, value);
    } else {
      target.value = value;
    }
    target.dispatchEvent(new InputEvent("input", { bubbles: true, cancelable: true }));
    target.dispatchEvent(new Event("change", { bubbles: true }));
    return;
  }
  if (target.isContentEditable) {
    target.focus();
    // Select all + insert for proper undo history & framework reactivity
    document.execCommand("selectAll", false, null);
    document.execCommand("insertText", false, value);
    if (!target.textContent.trim()) {
      // Fallback for browsers where execCommand is limited
      target.innerText = value;
      target.dispatchEvent(new InputEvent("input", { bubbles: true, cancelable: true }));
    }
  }
}

export function getInputText(target) {
  if (!target) return "";
  if (target.tagName === "TEXTAREA" || target.tagName === "INPUT") {
    return String(target.value || "").trim();
  }
  if (target.isContentEditable) {
    return String(target.textContent || "").trim();
  }
  return "";
}

export function isPromptInputElement(element) {
  if (!element) return false;
  if (element.tagName === "TEXTAREA") return true;
  if (element.tagName === "INPUT") {
    const type = (element.getAttribute("type") || "text").toLowerCase();
    return type === "text" || type === "search";
  }
  return element.isContentEditable;
}

export function getTargetInputElement() {
  if (state.activeInputEl && isPromptInputElement(state.activeInputEl)) return state.activeInputEl;

  // Gemini uses <rich-textarea> with an inner <p contenteditable> element
  const richTextarea = document.querySelector("rich-textarea");
  if (richTextarea) {
    // Try shadow root first, then light DOM fallback
    const root = richTextarea.shadowRoot || richTextarea;
    const geminiInput = root.querySelector("p[contenteditable]") ||
      root.querySelector("[contenteditable='true']") ||
      root.querySelector("[contenteditable]");
    if (geminiInput) {
      const rect = geminiInput.getBoundingClientRect();
      if (rect.width > 0 || rect.height > 0) return geminiInput;
    }
    // rich-textarea itself can be contenteditable
    if (richTextarea.isContentEditable) return richTextarea;
  }

  const selectors = [
    "textarea",
    "div[role='textbox']",
    "[contenteditable='true']",
    "p[contenteditable='true']",
    "input[type='text']",
    "input[type='search']"
  ];
  for (const selector of selectors) {
    const elements = Array.from(document.querySelectorAll(selector));
    const visible = elements.find((el) => {
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    });
    if (visible && isPromptInputElement(visible)) return visible;
  }
  return null;
}
