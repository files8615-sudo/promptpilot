import { state } from "./state";
import { maybeInjectUiRequirements, setInputValue, getInputText } from "./utils";
import { requestLiveSuggestions, setForceUiRequirementsPreference } from "./api";
import { MIN_SUGGESTION_INPUT_LENGTH, SUGGESTION_DEBOUNCE_MS } from "./config";

let _shadowRootRef = null;

function getShadowRoot() {
  if (state.extensionContextInvalidated) {
    return _shadowRootRef || document.body;
  }
  let host = document.getElementById("prompt-intelligence-root");
  if (!host) {
    host = document.createElement("div");
    host.id = "prompt-intelligence-root";
    
    // We attach closed mode so that host page scripts cannot inspect internal nodes!
    const shadowRoot = host.attachShadow({ mode: "closed" });
    
    // Scoped styles inside Shadow DOM
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = chrome.runtime?.getURL ? chrome.runtime.getURL("content.css") : "content.css";
    shadowRoot.appendChild(link);

    // Mousedown listener to bypass event retargeting
    shadowRoot.addEventListener("mousedown", () => {
      state.lastMousedownInsideExtension = true;
    });

    _shadowRootRef = shadowRoot;

    // SRE-grade MutationObserver to prevent deleting or altering shadow host by page scripts:
    const observer = new MutationObserver(() => {
      if (!document.body.contains(host)) {
        try {
          document.body.appendChild(host);
        } catch (e) {
          console.error("[PI] Failed to re-append shadow host:", e);
        }
      }
    });
    observer.observe(document.body, { childList: true, subtree: true });

    document.body.appendChild(host);
  }
  return _shadowRootRef;
}

const uiCleanupTasks = {
  panel: [],
  suggestion: [],
};

function registerUiCleanup(owner, task) {
  uiCleanupTasks[owner].push(task);
  return task;
}

function runUiCleanupTasks(owner) {
  const tasks = uiCleanupTasks[owner];
  while (tasks.length > 0) {
    const task = tasks.pop();
    try {
      task();
    } catch {
      /* ignore */
    }
  }
}

export function showContextInvalidatedMessage() {
  if (state.inlinePanel) {
    const contentEl = state.inlinePanel.querySelector(".pi-inline-content");
    const metaEl = state.inlinePanel.querySelector(".pi-inline-meta");
    if (contentEl) contentEl.textContent = "Extension updated. Please refresh this tab, then try again.";
    if (metaEl) metaEl.textContent = "Extension context invalidated";
  }
  if (state.suggestionBox) {
    const statusEl = state.suggestionBox.querySelector(".pi-suggest-status");
    const listEl = state.suggestionBox.querySelector(".pi-suggest-list");
    if (statusEl) statusEl.textContent = "Extension context invalidated.";
    if (listEl) {
      listEl.replaceChildren();
      const empty = document.createElement("div");
      empty.className = "pi-suggest-empty";
      empty.textContent = "Please perform a Hard Refresh (Ctrl+Shift+R) to reload the extension.";
      listEl.appendChild(empty);
    }
  }
}

export function cleanupFloatingButton() {
  if (state.floatingButton) { state.floatingButton.remove(); state.floatingButton = null; }
}

export function cleanupPanel() {
  if (state.inlinePanel) { state.inlinePanel.remove(); state.inlinePanel = null; }
  runUiCleanupTasks("panel");
}

export function cleanupSuggestionBox() {
  if (state.suggestionDebounceTimer) { clearTimeout(state.suggestionDebounceTimer); state.suggestionDebounceTimer = null; }
  state.suggestionRequestVersion += 1;
  if (state.suggestionBox) { state.suggestionBox.remove(); state.suggestionBox = null; }
  runUiCleanupTasks("suggestion");
}

function positionSuggestionBox(box) {
  const boxW = box.offsetWidth || 480;
  box.style.top = "80px";
  box.style.left = `${Math.max(12, Math.round((window.innerWidth - boxW) / 2))}px`;
}

function makeSuggestionBoxDraggable(box) {
  const handle = box.querySelector(".pi-suggest-header");
  if (!handle) return;
  let drag = null;
  const onMouseDown = (e) => {
    if (e.button !== 0) return;
    // Allow clicks on select and button elements
    if (e.target.closest("select, button")) return;
    
    const r = box.getBoundingClientRect();
    drag = { ox: e.clientX - r.left, oy: e.clientY - r.top };
    e.preventDefault();
  };
  const onMouseMove = (e) => {
    if (!drag) return;
    box.style.left = `${Math.max(0, Math.min(e.clientX - drag.ox, window.innerWidth - box.offsetWidth))}px`;
    box.style.top = `${Math.max(0, Math.min(e.clientY - drag.oy, window.innerHeight - box.offsetHeight))}px`;
  };
  const onMouseUp = () => { drag = null; };
  handle.addEventListener("mousedown", onMouseDown);
  document.addEventListener("mousemove", onMouseMove);
  document.addEventListener("mouseup", onMouseUp);
  registerUiCleanup("suggestion", () => {
    handle.removeEventListener("mousedown", onMouseDown);
    document.removeEventListener("mousemove", onMouseMove);
    document.removeEventListener("mouseup", onMouseUp);
  });
}

function getModeBadgeLabel(mode) {
  const normalized = (mode || "auto").toLowerCase();
  const labelMap = { auto: "AUTO", fast: "FAST", pro: "PRO", architect: "ARCHITECT" };
  return labelMap[normalized] || "AUTO";
}

function syncModeBadge(container) {
  if (!container) return;
  const badge = container.querySelector(".pi-level-badge");
  if (!badge) return;
  badge.textContent = `${getModeBadgeLabel(state.uiMode)} MODE`;
}

function tokenizeDiff(text) {
  return String(text || "")
    .replace(/\s+/g, " ")
    .trim()
    .split(/(\s+)/)
    .filter(Boolean);
}

function buildDiffSegments(originalText, optimizedText) {
  const original = tokenizeDiff(originalText);
  const optimized = tokenizeDiff(optimizedText);
  const rows = original.length;
  const cols = optimized.length;
  const table = Array.from({ length: rows + 1 }, () => Array(cols + 1).fill(0));

  for (let row = rows - 1; row >= 0; row -= 1) {
    for (let col = cols - 1; col >= 0; col -= 1) {
      table[row][col] = original[row] === optimized[col]
        ? table[row + 1][col + 1] + 1
        : Math.max(table[row + 1][col], table[row][col + 1]);
    }
  }

  const segments = [];
  let row = 0;
  let col = 0;

  const push = (type, text) => {
    if (!text) return;
    const last = segments[segments.length - 1];
    if (last && last.type === type) {
      last.text += text;
      return;
    }
    segments.push({ type, text });
  };

  while (row < rows && col < cols) {
    if (original[row] === optimized[col]) {
      push("same", original[row]);
      row += 1;
      col += 1;
      continue;
    }
    if (table[row + 1][col] >= table[row][col + 1]) {
      push("remove", original[row]);
      row += 1;
    } else {
      push("add", optimized[col]);
      col += 1;
    }
  }

  while (row < rows) {
    push("remove", original[row]);
    row += 1;
  }

  while (col < cols) {
    push("add", optimized[col]);
    col += 1;
  }

  return segments;
}

function buildDiffNodes(originalText, optimizedText, side) {
  const segments = buildDiffSegments(originalText, optimizedText);
  const fragment = document.createDocumentFragment();
  segments.forEach((segment) => {
    if (segment.type === "same") {
      fragment.appendChild(document.createTextNode(segment.text));
      return;
    }
    if (side === "original" && segment.type === "remove") {
      const span = document.createElement("span");
      span.style.cssText = "background:#fee2e2;color:#991b1b;text-decoration:line-through;border-radius:4px;padding:0 2px;";
      span.textContent = segment.text;
      fragment.appendChild(span);
      return;
    }
    if (side === "optimized" && segment.type === "add") {
      const span = document.createElement("span");
      span.style.cssText = "background:#dcfce7;color:#166534;border-radius:4px;padding:0 2px;";
      span.textContent = segment.text;
      fragment.appendChild(span);
      return;
    }
    fragment.appendChild(document.createTextNode(segment.text));
  });
  return fragment;
}

export function renderSuggestionChips(target, suggestions) {
  if (!state.suggestionBox) return;
  const list = state.suggestionBox.querySelector(".pi-suggest-list");
  if (!list) return;
  list.replaceChildren();
  if (!suggestions || suggestions.length === 0) {
    const empty = document.createElement("div");
    empty.className = "pi-suggest-empty";
    empty.textContent = "Keep typing for better suggestions.";
    list.appendChild(empty);
    return;
  }
  suggestions.forEach((text) => {
    const chip = document.createElement("button");
    chip.className = "pi-suggest-chip";
    chip.textContent = text.length > 140 ? `${text.slice(0, 137)}...` : text;
    chip.title = text;
    chip.addEventListener("click", () => {
      setInputValue(target, maybeInjectUiRequirements(text, state.forceUiRequirements));
      cleanupSuggestionBox();
    });
    list.appendChild(chip);
  });
}

export async function fetchAndRenderSuggestions(target, immediate = false) {
  if (!state.suggestionBox || !target) return;
  const text = getInputText(target);
  const statusEl = state.suggestionBox.querySelector(".pi-suggest-status");
  if (text.length < MIN_SUGGESTION_INPUT_LENGTH) {
    renderSuggestionChips(target, []);
    if (statusEl) statusEl.textContent = "Type a little more to get live suggestions.";
    state.cachedSuggestions = null;
    return;
  }
  
  const tone = state.uiMode === "architect" ? state.suggestionBox.querySelector(".pi-suggest-tone")?.value : "";
  const format = state.uiMode === "architect" ? state.suggestionBox.querySelector(".pi-suggest-format")?.value : "";

  if (!immediate && state.cachedSuggestions && state.cachedSuggestionText === text && state.cachedSuggestionMode === state.uiMode && state.cachedUiRequirements === state.forceUiRequirements) {
    renderSuggestionChips(target, state.cachedSuggestions);
    if (statusEl) statusEl.textContent = "Suggestions retrieved.";
    return;
  }

  const requestVersion = ++state.suggestionRequestVersion;
  if (statusEl) statusEl.textContent = immediate ? "Refreshing suggestions..." : "Analyzing...";
  state.suggestionBox.classList.add("pi-suggest-loading");
  try {
    const suggestions = await requestLiveSuggestions(text, requestVersion, tone, format);
    if (!suggestions) return;
    
    state.cachedSuggestions = suggestions;
    state.cachedSuggestionText = text;
    state.cachedSuggestionMode = state.uiMode;
    state.cachedUiRequirements = state.forceUiRequirements;
    
    renderSuggestionChips(target, suggestions);
    if (statusEl) statusEl.textContent = "Suggestions updated.";
  } catch {
    if (requestVersion !== state.suggestionRequestVersion) return;
    renderSuggestionChips(target, []);
    if (statusEl) statusEl.textContent = "Unable to load suggestions.";
  } finally {
    state.suggestionBox?.classList.remove("pi-suggest-loading");
  }
}

export function queueLiveSuggestions(target) {
  if (state.suggestionDebounceTimer) clearTimeout(state.suggestionDebounceTimer);
  state.suggestionDebounceTimer = setTimeout(() => fetchAndRenderSuggestions(target, false), SUGGESTION_DEBOUNCE_MS);
}

export function createSuggestionBox(target) {
    cleanupSuggestionBox();
    const box = document.createElement("div");
    box.dataset.mode = state.uiMode;
    box.className = "pi-suggest-box";

    // ── Header ──
    const header = document.createElement("div");
    header.className = "pi-suggest-header";
    header.title = "Drag to move";
    const dragIcon = document.createElement("span");
    dragIcon.className = "pi-suggest-drag-icon";
    dragIcon.textContent = "⠿";
    const title = document.createElement("p");
    title.className = "pi-suggest-title";
    title.textContent = "⚡ Prompt Intelligence";

    // Pill mode tabs
    const modeToggle = document.createElement("div");
    modeToggle.className = "pi-mode-toggle";
    const MODES_S = [["auto","Auto"],["fast","Fast"],["pro","Pro"],["architect","Arch"]];
    const pillsS = {};
    MODES_S.forEach(([value, label]) => {
      const pill = document.createElement("button");
      pill.type = "button";
      pill.className = "pi-mode-pill" + (state.uiMode === value ? " active" : "");
      pill.textContent = label;
      pill.dataset.mode = value;
      pill.addEventListener("click", () => {
        state.uiMode = value;
        state.manualModeOverride = true;
        box.dataset.mode = value;
        Object.values(pillsS).forEach(p => p.classList.remove("active"));
        pill.classList.add("active");
        syncModeBadge(box);
        fetchAndRenderSuggestions(target, true);
      });
      pillsS[value] = pill;
      modeToggle.appendChild(pill);
    });

    const headerActions = document.createElement("div");
    headerActions.className = "pi-suggest-header-actions";
    const refreshBtn = document.createElement("button");
    refreshBtn.type = "button";
    refreshBtn.className = "pi-suggest-refresh-icon";
    refreshBtn.innerHTML = "&#8635; Regenerate";
    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "pi-suggest-close";
    closeBtn.textContent = "✕";
    headerActions.append(refreshBtn, closeBtn);
    header.append(dragIcon, title, modeToggle, headerActions);

    // ── Level badge ──
    const levelContainer = document.createElement("div");
    levelContainer.className = "pi-level-badge-container";
    const levelBadge = document.createElement("span");
    levelBadge.className = "pi-level-badge";
    levelBadge.dataset.level = state.detectedComplexityLevel || "basic";
    levelBadge.textContent = `${getModeBadgeLabel(state.uiMode)} MODE`;
    levelContainer.appendChild(levelBadge);

    // ── Toolbar ──
    const toolbar = document.createElement("div");
    toolbar.className = "pi-suggest-toolbar";
    const status = document.createElement("span");
    status.className = "pi-suggest-status";
    status.textContent = "Fetching suggestions…";
    const advancedControl = document.createElement("div");
    advancedControl.className = "pi-advanced-control";
    advancedControl.style.cssText = "margin-left:auto;display:flex;gap:4px;";
    const tone = document.createElement("select");
    tone.className = "pi-suggest-settings-select pi-suggest-tone";
    [["","Auto Tone"],["professional","Professional"],["friendly","Friendly"],["technical","Technical"]].forEach(([v,l]) => {
      const o = document.createElement("option"); o.value=v; o.textContent=l; tone.appendChild(o);
    });
    const format = document.createElement("select");
    format.className = "pi-suggest-settings-select pi-suggest-format";
    [["","Auto Format"],["step-by-step guide","Step-by-step"],["bullet list","Bullet List"]].forEach(([v,l]) => {
      const o = document.createElement("option"); o.value=v; o.textContent=l; format.appendChild(o);
    });
    advancedControl.append(tone, format);
    toolbar.append(status, advancedControl);

    const list = document.createElement("div");
    list.className = "pi-suggest-list";
    const resizeHint = document.createElement("div");
    resizeHint.className = "pi-suggest-resize-hint";
    resizeHint.textContent = "⤡ drag corner to resize";

    box.append(header, levelContainer, toolbar, list, resizeHint);
    refreshBtn.addEventListener("click", () => fetchAndRenderSuggestions(target, true));
    closeBtn.addEventListener("click", cleanupSuggestionBox);
    getShadowRoot().appendChild(box);
    syncModeBadge(box);
    positionSuggestionBox(box);
    makeSuggestionBoxDraggable(box);
    state.suggestionBox = box;
    queueLiveSuggestions(target);
}

function positionElementNearRect(element, rect, yOffset) {
  const padding = 12;
  const viewportH = window.innerHeight;
  const viewportW = window.innerWidth;
  
  // Measure element after appending.
  // Default to 32 for buttons, 380 for panel if not yet rendered.
  const isButton = element.classList.contains("pi-floating-btn");
  const elementH = element.offsetHeight || (isButton ? 32 : 380);
  const elementW = element.offsetWidth || (isButton ? 120 : 420);
  
  let top = rect.bottom + yOffset;
  let left = rect.left;
  
  // Flip to top if not enough space at bottom
  if (rect.bottom + yOffset + elementH > viewportH) {
    top = rect.top - elementH - yOffset;
  }
  
  // Ensure not off-top
  top = Math.max(padding, top);
  
  // Keep within horizontal bounds
  left = Math.max(padding, Math.min(left, viewportW - elementW - padding));
  
  element.style.top = `${top}px`;
  element.style.left = `${left}px`;
}

export function createFloatingButton(rect, onOptimizeClick) {
  cleanupFloatingButton();
  const btn = document.createElement("button");
  btn.className = "pi-floating-btn";
  btn.textContent = "Optimize with PI";
  positionElementNearRect(btn, rect, 8);
  btn.addEventListener("click", onOptimizeClick);
  getShadowRoot().appendChild(btn);
  state.floatingButton = btn;
}

export function createPanel(rect, cancelActiveStream, toggleSiteEnabled, onOptimizeClick, replaceSelectionText, onModeChange) {
  cleanupPanel();
  const panel = document.createElement("div");
  panel.className = "pi-inline-panel";
  panel.dataset.mode = state.uiMode;
  positionElementNearRect(panel, rect, 42);

  // ── Header ──
  const header = document.createElement("div");
  header.className = "pi-inline-header";
  const title = document.createElement("p");
  title.className = "pi-inline-title";
  title.textContent = "⚡ Prompt Intelligence";

  // Pill mode tabs (replaces native select)
  const modeToggle = document.createElement("div");
  modeToggle.className = "pi-mode-toggle";
  const MODES_P = [["auto","Auto"],["fast","Fast"],["pro","Pro"],["architect","Arch"]];
  const pillsP = {};
  // Keep a hidden select for state sync compatibility
  const modeSelect = document.createElement("select");
  modeSelect.className = "pi-mode-select";
  modeSelect.style.display = "none";
  MODES_P.forEach(([value, label]) => {
    const opt = document.createElement("option"); opt.value=value; opt.textContent=label;
    if (state.uiMode === value) opt.selected=true;
    modeSelect.appendChild(opt);
    const pill = document.createElement("button");
    pill.type = "button";
    pill.className = "pi-mode-pill" + (state.uiMode === value ? " active" : "");
    pill.textContent = label;
    pill.dataset.mode = value;
    pill.addEventListener("click", () => {
      state.uiMode = value;
      state.manualModeOverride = true;
      panel.dataset.mode = value;
      modeSelect.value = value;
      Object.values(pillsP).forEach(p => p.classList.remove("active"));
      pill.classList.add("active");
      syncModeBadge(panel);
      if (onModeChange) onModeChange(value); else onOptimizeClick();
    });
    pillsP[value] = pill;
    modeToggle.appendChild(pill);
  });
  modeToggle.appendChild(modeSelect);

  const closeBtn = document.createElement("button");
  closeBtn.className = "pi-inline-close";
  closeBtn.type = "button";
  closeBtn.textContent = "✕";
  header.append(title, modeToggle, closeBtn);

  // ── Level badge ──
  const levelContainer = document.createElement("div");
  levelContainer.className = "pi-level-badge-container";
  const levelBadge = document.createElement("span");
  levelBadge.className = "pi-level-badge";
  levelBadge.dataset.level = state.detectedComplexityLevel || "basic";
  levelBadge.textContent = `${getModeBadgeLabel(state.uiMode)} MODE`;
  levelContainer.appendChild(levelBadge);

  const content = document.createElement("div");
  content.className = "pi-inline-content";
  content.textContent = "Analyzing selection…";

  // ── Action buttons ──
  const actions = document.createElement("div");
  actions.className = "pi-inline-actions";
  const replaceBtn = document.createElement("button");
  replaceBtn.className = "pi-btn-primary pi-replace-btn";
  replaceBtn.disabled = true;
  replaceBtn.textContent = "⊞ Preview diff";
  const autofillBtn = document.createElement("button");
  autofillBtn.className = "pi-btn-secondary pi-autofill-btn";
  autofillBtn.disabled = true;
  autofillBtn.textContent = "Auto fill";
  const copyBtn = document.createElement("button");
  copyBtn.className = "pi-btn-secondary pi-copy-btn";
  copyBtn.disabled = true;
  copyBtn.textContent = "Copy";
  const regenerateBtn = document.createElement("button");
  regenerateBtn.className = "pi-btn-secondary pi-regenerate-btn";
  regenerateBtn.type = "button";
  regenerateBtn.textContent = "↻ Regenerate";
  const forceUiBtn = document.createElement("button");
  forceUiBtn.className = "pi-btn-secondary pi-force-ui-btn pi-advanced-control";
  forceUiBtn.type = "button";
  forceUiBtn.textContent = "Force UI: Off";
  const cancelBtn = document.createElement("button");
  cancelBtn.className = "pi-btn-danger pi-cancel-btn";
  cancelBtn.disabled = true;
  cancelBtn.textContent = "✕ Cancel";
  const toggleSiteBtn = document.createElement("button");
  toggleSiteBtn.className = "pi-btn-secondary pi-toggle-site-btn pi-advanced-control";
  toggleSiteBtn.type = "button";
  toggleSiteBtn.textContent = "Disable Site";
  actions.append(replaceBtn, autofillBtn, copyBtn, regenerateBtn, forceUiBtn, cancelBtn, toggleSiteBtn);

  const preview = document.createElement("div");
  preview.className = "pi-inline-preview";
  preview.style.display = "none";
  const previewTitle = document.createElement("p");
  previewTitle.textContent = "Diff Preview";
  const oldBlock = document.createElement("div");
  oldBlock.className = "pi-inline-diff-block pi-inline-diff-old";
  const newBlock = document.createElement("div");
  newBlock.className = "pi-inline-diff-block pi-inline-diff-new";
  const editBox = document.createElement("textarea");
  editBox.className = "pi-inline-edit";
  editBox.style.cssText = "display:none;width:100%;min-height:120px;margin-top:8px;padding:10px;border:1px solid #cbd5e1;border-radius:10px;font-size:12px;line-height:1.6;background:#fff;color:#0f172a;";
  const previewActions = document.createElement("div");
  previewActions.className = "pi-inline-preview-actions";
  const acceptBtn = document.createElement("button");
  acceptBtn.className = "pi-btn-primary pi-accept-btn";
  acceptBtn.textContent = "Accept replace";
  const rejectBtn = document.createElement("button");
  rejectBtn.className = "pi-btn-secondary pi-reject-btn";
  rejectBtn.textContent = "Reject";
  previewActions.append(acceptBtn, rejectBtn);
  preview.append(previewTitle, oldBlock, newBlock, editBox, previewActions);

  const meta = document.createElement("div");
  meta.className = "pi-inline-meta";
  meta.textContent = "Streaming inline suggestion";
  const resizeHint = document.createElement("div");
  resizeHint.className = "pi-inline-resize-hint";
  resizeHint.textContent = "⤡ drag corner to resize";

  panel.append(header, levelContainer, content, actions, preview, meta, resizeHint);
  
  closeBtn.addEventListener("click", cleanupPanel);
  cancelBtn.addEventListener("click", cancelActiveStream);
  toggleSiteBtn.addEventListener("click", toggleSiteEnabled);
  regenerateBtn.addEventListener("click", () => onOptimizeClick(true));
  acceptBtn.addEventListener("click", replaceSelectionText);
  rejectBtn.addEventListener("click", () => { preview.style.display = "none"; });
  replaceBtn.addEventListener("click", () => {
    const originalText = state.originalSelectedText || "";
    const optimizedText = state.latestOptimizedText || "";
    oldBlock.replaceChildren(buildDiffNodes(originalText, optimizedText, "original"));
    newBlock.replaceChildren(buildDiffNodes(originalText, optimizedText, "optimized"));
    editBox.value = optimizedText;
    editBox.style.display = "block";
    preview.style.display = "block";
  });

  editBox.addEventListener("input", () => {
    state.latestOptimizedText = editBox.value;
    const originalText = state.originalSelectedText || "";
    newBlock.replaceChildren(buildDiffNodes(originalText, state.latestOptimizedText || "", "optimized"));
  });
  
  forceUiBtn.addEventListener("click", async () => {
    state.forceUiRequirements = !state.forceUiRequirements;
    await setForceUiRequirementsPreference(state.forceUiRequirements);
    forceUiBtn.textContent = `Force UI: ${state.forceUiRequirements ? 'On' : 'Off'}`;
  });

  const dragHeader = header;
  let drag = null;
  const onMouseDown = (e) => { 
    if (e.button === 0) { 
      // Allow interaction with dropdown/close button
      if (e.target.closest("select, button")) return;
      
      const r = panel.getBoundingClientRect(); 
      drag = { ox: e.clientX - r.left, oy: e.clientY - r.top }; 
      e.preventDefault(); 
    } 
  };
  dragHeader.addEventListener("mousedown", onMouseDown);
  const onPanelMouseMove = (e) => { if (drag) { panel.style.left = `${Math.max(8, window.scrollX + e.clientX - drag.ox)}px`; panel.style.top = `${Math.max(8, window.scrollY + e.clientY - drag.oy)}px`; } };
  const onPanelMouseUp = () => { drag = null; };
  document.addEventListener("mousemove", onPanelMouseMove);
  document.addEventListener("mouseup", onPanelMouseUp);
  registerUiCleanup("panel", () => {
    header.removeEventListener("mousedown", onMouseDown);
    document.removeEventListener("mousemove", onPanelMouseMove);
    document.removeEventListener("mouseup", onPanelMouseUp);
  });

  getShadowRoot().appendChild(panel);
  syncModeBadge(panel);
  state.inlinePanel = panel;
  return panel;
}

export function updateLevelBadge(panel, analysis) {
  if (!panel) return;
  state.detectedComplexityLevel = analysis.complexity;
  state.detectedLevelBadge = analysis.levelBadge || "⚪";
  state.detectedLevelLabel = analysis.levelLabel || "Unknown";
  state.suggestedMode = analysis.suggestedMode || null;

  const badge = panel.querySelector(".pi-level-badge");
  if (badge) {
    badge.textContent = `${getModeBadgeLabel(state.uiMode)} MODE`;
    badge.dataset.level = state.detectedComplexityLevel;
    badge.title = `Detected complexity: ${state.detectedLevelLabel || "Unknown"}`;
  }
}

export function renderExpertQualityMeter(panel, compliance) {
  if (!panel || !compliance) return;
  const rawScore = Number(compliance.compliance_score);
  if (!Number.isFinite(rawScore)) return;
  const score = Math.max(0, Math.min(100, rawScore));
  let meter = panel.querySelector(".pi-quality-meter");
  if (!meter) {
    meter = document.createElement("div");
    meter.className = "pi-quality-meter";
    const badgeContainer = panel.querySelector(".pi-level-badge-container");
    if (badgeContainer && badgeContainer.parentNode) {
      badgeContainer.insertAdjacentElement("afterend", meter);
    } else {
      panel.appendChild(meter);
    }
  }
  const band = score >= 90 ? "Excellent" : score >= 75 ? "Strong" : score >= 60 ? "Fair" : "Weak";
  const fillColor = score >= 90 ? "#16a34a" : score >= 75 ? "#2563eb" : score >= 60 ? "#d97706" : "#dc2626";
  meter.replaceChildren();
  const header = document.createElement("div");
  header.style.cssText = "display:flex;justify-content:space-between;align-items:center;font-size:12px;color:#334155;margin:0 0 4px;";
  const title = document.createElement("strong");
  title.textContent = "Expert Prompt Quality Meter";
  const value = document.createElement("span");
  value.textContent = `${Math.round(score)}/100 (${band})`;
  header.append(title, value);
  const track = document.createElement("div");
  track.style.cssText = "height:8px;background:#e2e8f0;border-radius:999px;overflow:hidden;";
  const fill = document.createElement("div");
  fill.style.cssText = `height:100%;width:${score}%;background:${fillColor};transition:width 160ms ease;`;
  track.appendChild(fill);
  meter.append(header, track);
}

export function renderModeCompliance(panel, compliance) {
  if (!panel || !compliance) return;
  let el = panel.querySelector(".pi-mode-compliance");
  if (!el) {
    el = document.createElement("div");
    el.className = "pi-mode-compliance";
    const badgeContainer = panel.querySelector(".pi-level-badge-container");
    const contentEl = panel.querySelector(".pi-inline-content");
    if (badgeContainer && badgeContainer.parentNode) {
      badgeContainer.insertAdjacentElement("afterend", el);
    } else if (contentEl && contentEl.parentNode) {
      contentEl.insertAdjacentElement("beforebegin", el);
    } else {
      panel.appendChild(el);
    }
  }
  const mode = (compliance.mode_effective || "unknown").toUpperCase();
  const score = compliance.compliance_score ?? 0;
  const passed = Boolean(compliance.compliance_passed);
  const rules = compliance.rule_results || {};
  const renderArchitectBreakdown = () => {
    const reasonMap = {
      persona_defined: "Missing clear persona role/seniority.",
      backend_defined: "Backend scope missing API/schema/service detail.",
      metrics_measurable: "Add numeric metrics with timeframe.",
      low_repetition: "Too many repeated bullets across sections.",
      boundary_defined: "System boundary is not clearly in/out-of-scope.",
      system_type_defined: "Define system type (distributed backend vs simulation/blockchain).",
      scale_assumptions_defined: "Add scale assumptions (agents/concurrency volume).",
      priority_resolution_defined: "Explicitly resolve business vs protocol priority.",
      io_defined: "Optimizer inputs/outputs are not explicitly defined.",
      consensus_protocol_defined: "Define explicit agent consensus protocol.",
      formal_protocol_criteria_defined: "Add fault threshold + message bounds + convergence criteria.",
      observability_defined: "Add observability/logging and telemetry signals.",
      routing_constraints_defined: "Latency/cost thresholds are missing.",
      route_logic_defined: "Define when FAST vs PRO vs ARCHITECT triggers.",
      byzantine_threshold_defined: "Add failure threshold (e.g., Byzantine f < n/3).",
      token_constraints_defined: "Token budget threshold is missing.",
      compression_rule_defined: "Add compression method + reduction target (%).",
      failure_section_nonempty: "Failure Modes & Mitigations section is empty.",
      success_metrics_nonempty: "Success Metrics section is empty.",
      evaluation_defined: "Scoring method is not clearly defined.",
      scoring_formula_scale_defined: "Missing explicit 0-100 weighted formula.",
    };
    const tracked = [
      ["persona_defined", "Persona"],
      ["backend_defined", "Backend"],
      ["metrics_measurable", "Metrics"],
      ["low_repetition", "Repetition"],
      ["boundary_defined", "Boundary"],
      ["system_type_defined", "System Type"],
      ["scale_assumptions_defined", "Scale"],
      ["priority_resolution_defined", "Priority"],
      ["io_defined", "I/O"],
      ["consensus_protocol_defined", "Consensus"],
      ["formal_protocol_criteria_defined", "Protocol Criteria"],
      ["observability_defined", "Observability"],
      ["routing_constraints_defined", "Latency/Cost"],
      ["route_logic_defined", "Mode Routing"],
      ["byzantine_threshold_defined", "Failure Threshold"],
      ["token_constraints_defined", "Token Budget"],
      ["compression_rule_defined", "Compression"],
      ["failure_section_nonempty", "Failure Modes"],
      ["success_metrics_nonempty", "Success Metrics"],
      ["evaluation_defined", "Scoring"],
      ["scoring_formula_scale_defined", "Formula/Scale"],
    ];

    const container = document.createElement("div");
    container.style.cssText = "margin-top:6px;padding:8px;border:1px solid #e2e8f0;border-radius:8px;background:#f8fafc;";
    const title = document.createElement("div");
    title.style.cssText = "font-size:11px;font-weight:700;color:#334155;margin-bottom:6px;";
    title.textContent = "ARCHITECT Rule Breakdown";
    const grid = document.createElement("div");
    grid.style.cssText = "display:grid;gap:4px;font-size:12px;color:#334155;";

    let hasRows = false;
    tracked.forEach(([key, label]) => {
      if (typeof rules[key] !== "boolean") return;
      hasRows = true;
      const row = document.createElement("div");
      row.style.cssText = "display:flex;flex-direction:column;gap:2px;";
      
      const header = document.createElement("div");
      header.style.cssText = "display:flex;justify-content:space-between;align-items:center;gap:8px;";
      
      const spanLabel = document.createElement("span");
      spanLabel.textContent = label;
      
      const chip = document.createElement("span");
      const ok = rules[key];
      chip.style.cssText = `display:inline-block;padding:2px 6px;border-radius:999px;font-size:11px;font-weight:600;${ok ? "background:#dcfce7;color:#166534;" : "background:#fee2e2;color:#991b1b;"}`;
      chip.textContent = ok ? "PASS" : "FAIL";
      
      header.append(spanLabel, chip);
      row.appendChild(header);

      if (!ok) {
        const hint = document.createElement("div");
        hint.style.cssText = "font-size:11px;color:#b45309;margin-top:2px;";
        hint.textContent = reasonMap[key] || "Rule failed. Add required detail.";
        row.appendChild(hint);
      }
      grid.appendChild(row);
    });

    if (!hasRows) return null;
    container.append(title, grid);
    return container;
  };

  if (passed) {
    el.textContent = `Mode ${mode}: compliant (${score}%).`;
    if (mode === "ARCHITECT") {
      const breakdown = renderArchitectBreakdown();
      if (breakdown) el.appendChild(breakdown);
    }
    return;
  }
  const failed = (compliance.failed_rules || []).slice(0, 2).join(" | ");
  el.textContent = `Mode ${mode}: needs work (${score}%). ${failed}`;
  if (mode === "ARCHITECT") {
    const breakdown = renderArchitectBreakdown();
    if (breakdown) el.appendChild(breakdown);
  }
}

export function renderDiagnostics(panel, diagnostics) {
  if (!panel || !diagnostics) return;
  const { compressionReport, predictabilityReport, debuggerReport } = diagnostics;
  let el = panel.querySelector(".pi-diagnostics");
  if (!el) {
    el = document.createElement("div");
    el.className = "pi-diagnostics";
    const compliance = panel.querySelector(".pi-mode-compliance");
    if (compliance && compliance.parentNode) {
      compliance.insertAdjacentElement("afterend", el);
    } else {
      panel.appendChild(el);
    }
  }
  const lines = [];
  if (compressionReport) {
    const div = document.createElement("div");
    const strong = document.createElement("strong");
    strong.textContent = "Compression:";
    div.append(strong, document.createTextNode(` Saved ${Math.round(Number(compressionReport.reduction_pct || 0))}% tokens -> INR ${(compressionReport.cost_saved_inr || 0)}`));
    lines.push(div);
  }
  if (predictabilityReport) {
    const div = document.createElement("div");
    const strong = document.createElement("strong");
    strong.textContent = "Predictability:";
    div.append(
      strong,
      document.createTextNode(
        ` Consistency ${predictabilityReport.consistency_pct || 0}% | Hallucination ${String(predictabilityReport.hallucination_risk || "unknown")} | Structure ${String(predictabilityReport.structure_reliability || "unknown")}`
      )
    );
    lines.push(div);
  }
  if (debuggerReport?.suggested_fixes?.length) {
    const div = document.createElement("div");
    const strong = document.createElement("strong");
    strong.textContent = "Debug Hint:";
    div.append(strong, document.createTextNode(` ${String(debuggerReport.suggested_fixes[0])}`));
    lines.push(div);
  }
  el.replaceChildren(...lines);
}

export function renderSmartSuggestion(panel, analysis, currentMode, onTriggerUpgrade) {
  // 1. Logic suppression
  if (state.manualModeOverride) return;
  
  // If user is already in a mode equal to or higher than the suggested mode, don't prompt
  const modePower = { "auto": 0, "fast": 1, "pro": 2, "architect": 3 };
  const currentPower = modePower[currentMode] || 0;
  const suggestedPower = modePower[analysis.suggestedMode] || 0;
  
  if (currentMode !== "auto" && currentPower >= suggestedPower) return;
  
  // 2. Clear existing hint
  const existing = panel.querySelector(".pi-smart-hint");
  if (existing) existing.remove();

  // 3. Expert confirmation (special case)
  if (analysis.complexity === "expert") {
    const chip = document.createElement("div");
    chip.className = "pi-smart-hint pi-expert-confirmation";
    const content = document.createElement("div");
    content.className = "pi-hint-content";
    const icon = document.createElement("span");
    icon.className = "pi-hint-icon";
    icon.textContent = "🏗️";
    const text = document.createElement("span");
    text.className = "pi-hint-text";
    text.textContent = "Expert level detected. Architecture optimized.";
    content.append(icon, text);
    chip.appendChild(content);
    const contentEl = panel.querySelector(".pi-inline-content");
    if (contentEl) panel.insertBefore(chip, contentEl);
    return;
  }

  // 4. Standard upgrade ladder
  const hint = document.createElement("div");
  hint.className = "pi-smart-hint";
  
  const targetMode = ["fast", "pro", "architect"].includes(analysis.suggestedMode) ? analysis.suggestedMode : "pro";
  const labelMap = { "fast": "FAST", "pro": "PRO", "architect": "ARCHITECT" };
  const targetLabel = labelMap[targetMode] || "a better mode";

  const hintContent = document.createElement("div");
  hintContent.className = "pi-hint-content";
  const hintIcon = document.createElement("span");
  hintIcon.className = "pi-hint-icon";
  hintIcon.textContent = "💡";
  const hintText = document.createElement("span");
  hintText.className = "pi-hint-text";
  hintText.append("Detected ");
  const strongComplexity = document.createElement("strong");
  strongComplexity.textContent = analysis.complexity || "unknown";
  const strongMode = document.createElement("strong");
  strongMode.textContent = targetLabel;
  hintText.append(strongComplexity, ". Switch to ", strongMode, "?");
  hintContent.append(hintIcon, hintText);

  const hintActions = document.createElement("div");
  hintActions.className = "pi-hint-actions";
  const primaryBtn = document.createElement("button");
  primaryBtn.className = "pi-hint-btn pi-hint-btn-primary";
  primaryBtn.type = "button";
  primaryBtn.textContent = `Upgrade to ${targetMode.charAt(0).toUpperCase() + targetMode.slice(1)}`;
  const closeBtn = document.createElement("button");
  closeBtn.className = "pi-hint-btn pi-hint-btn-close";
  closeBtn.type = "button";
  closeBtn.textContent = "✕";
  hintActions.append(primaryBtn, closeBtn);
  hint.append(hintContent, hintActions);

  primaryBtn.addEventListener("click", () => {
    hint.remove();
    onTriggerUpgrade(targetMode);
  });
  
  closeBtn.addEventListener("click", () => {
    hint.remove();
    state.manualModeOverride = true; // Dismissing also acts as a manual override
  });

  const contentEl = panel.querySelector(".pi-inline-content");
  if (contentEl) panel.insertBefore(hint, contentEl);
}

export function renderPartial(contentEl, text, streaming) {
  if (!streaming) { contentEl.textContent = text; return; }
  contentEl.replaceChildren();
  contentEl.append(document.createTextNode(text), Object.assign(document.createElement("span"), { className: "pi-cursor", textContent: "|" }));
}

export function startThinkingAnimation(contentEl) {
  const words = ["Optimizing", "your", "prompt..."];
  let idx = 0, current = "";
  renderPartial(contentEl, "", true);
  const timer = setInterval(() => {
    current = `${current}${current ? " " : ""}${words[idx]}`;
    renderPartial(contentEl, current, true);
    idx = (idx + 1) % words.length;
    if (idx === 0) current = "";
  }, 280);
  return () => clearInterval(timer);
}
export function renderQuotaExceeded(panel) {
  const contentEl = panel.querySelector(".pi-inline-content");
  const metaEl = panel.querySelector(".pi-inline-meta");
  if (contentEl) {
    contentEl.replaceChildren();
    const wrapper = document.createElement("div");
    wrapper.className = "pi-quota-exceeded";
    const heading = document.createElement("p");
    heading.style.cssText = "margin-bottom:8px; font-weight:600; color:#ef4444;";
    heading.textContent = "Quota Exceeded (20/20)";
    const body = document.createElement("p");
    body.style.cssText = "margin-bottom:12px; font-size:12px;";
    body.textContent = "You've reached your monthly limit on the Free plan.";
    const link = document.createElement("a");
    link.href = "http://localhost:8000/billing";
    link.target = "_blank";
    link.className = "pi-btn-primary pi-upgrade-btn";
    link.style.cssText = "text-decoration:none; display:inline-block; text-align:center;";
    link.textContent = "🚀 Upgrade to Pro";
    wrapper.append(heading, body, link);
    contentEl.appendChild(wrapper);
  }
  if (metaEl) metaEl.textContent = "Monthly limit reached";
  
  // Disable all output actions
  const actionBtns = [".pi-replace-btn", ".pi-autofill-btn", ".pi-copy-btn", ".pi-regenerate-btn"];
  actionBtns.forEach(c => { const btn = panel.querySelector(c); if (btn) btn.disabled = true; });
}

// ═══════════════════════════════════════════════════════════
//  PROMPTPILOT — New Premium UI Components
// ═══════════════════════════════════════════════════════════

import { scoreColor, scoreLabel } from "./scorer.js";

const PRESETS = [
  { id: "professional", icon: "💼", name: "Professional", desc: "Formal & polished" },
  { id: "shorter",      icon: "✂️", name: "Shorter",      desc: "Reduce by 40-50%" },
  { id: "longer",       icon: "📝", name: "Longer",       desc: "Add depth & detail" },
  { id: "creative",     icon: "🎨", name: "Creative",     desc: "Imaginative & vivid" },
  { id: "coding",       icon: "💻", name: "Coding",       desc: "Technical & precise" },
  { id: "academic",     icon: "🎓", name: "Academic",     desc: "Scholarly & rigorous" },
  { id: "business",     icon: "📊", name: "Business",     desc: "Results-focused" },
  { id: "marketing",    icon: "📣", name: "Marketing",    desc: "Persuasive & catchy" },
  { id: "seo",          icon: "🔍", name: "SEO",          desc: "Search-optimized" },
  { id: "email",        icon: "📧", name: "Email",        desc: "Clear & actionable" },
  { id: "interview",    icon: "🎯", name: "Interview",    desc: "Confident & prepared" },
  { id: "explain",      icon: "🧠", name: "Explain",      desc: "Simple & clear" },
];

// ── Floating Card ─────────────────────────────────────────────────────────────

/**
 * Create the glassmorphism floating card with Better/Cheaper/Faster/Safer actions.
 * Replaces the old createFloatingButton for input-typing context.
 *
 * @param {{ top: number, left: number }} pos — absolute page position
 * @param {object} opts
 * @param {function} opts.onBetter
 * @param {function} opts.onCheaper
 * @param {function} opts.onFaster
 * @param {function} opts.onSafer
 * @param {function} opts.onScoreClick
 * @param {number|null} opts.score
 * @returns {HTMLElement}
 */
export function createFloatingCard(pos, { onBetter, onCheaper, onFaster, onSafer, onScoreClick, score } = {}) {
  cleanupFloatingCard();

  const card = document.createElement("div");
  card.className = "pp-card";
  card.setAttribute("role", "toolbar");
  card.setAttribute("aria-label", "PromptPilot AI actions");
  card.style.cssText = `top:${pos.top}px; left:${pos.left}px;`;

  // Logo chip
  const logo = document.createElement("span");
  logo.className = "pp-card-logo";
  logo.textContent = "⚡ PP";
  logo.setAttribute("aria-hidden", "true");

  // Score ring
  const scoreRing = buildScoreRing(score);
  scoreRing.setAttribute("role", "button");
  scoreRing.setAttribute("aria-label", `Prompt score: ${score ?? "…"}`);
  scoreRing.setAttribute("tabindex", "0");
  if (onScoreClick) {
    scoreRing.addEventListener("click", onScoreClick);
    scoreRing.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onScoreClick(); } });
  }

  const divider1 = document.createElement("div");
  divider1.className = "pp-card-divider";
  divider1.setAttribute("aria-hidden", "true");

  // Action buttons
  const actions = document.createElement("div");
  actions.className = "pp-card-actions";

  const ACTIONS = [
    { cls: "pp-action-btn--better",  label: "Better",  title: "Rewrite for higher quality & clarity",    fn: onBetter },
    { cls: "pp-action-btn--cheaper", label: "Cheaper", title: "Reduce token count & cost",               fn: onCheaper },
    { cls: "pp-action-btn--faster",  label: "Faster",  title: "Make concise for faster response",        fn: onFaster },
    { cls: "pp-action-btn--safer",   label: "Safer",   title: "Remove sensitive data & ambiguity",       fn: onSafer },
  ];

  ACTIONS.forEach(({ cls, label, title, fn }) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `pp-action-btn ${cls}`;
    btn.textContent = label;
    btn.title = title;
    btn.setAttribute("aria-label", `${label}: ${title}`);
    if (fn) btn.addEventListener("click", () => { fn(); });
    actions.appendChild(btn);
  });

  const divider2 = document.createElement("div");
  divider2.className = "pp-card-divider";
  divider2.setAttribute("aria-hidden", "true");

  // Close button
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "pp-card-close";
  closeBtn.textContent = "✕";
  closeBtn.setAttribute("aria-label", "Dismiss PromptPilot card");
  closeBtn.addEventListener("click", cleanupFloatingCard);

  card.append(logo, scoreRing, divider1, actions, divider2, closeBtn);

  // Auto-hide after 8s of no interaction
  let hideTimer = setTimeout(() => fadeOutCard(card), 8000);
  const resetTimer = () => { clearTimeout(hideTimer); hideTimer = setTimeout(() => fadeOutCard(card), 8000); };
  card.addEventListener("mouseenter", () => clearTimeout(hideTimer));
  card.addEventListener("mouseleave", resetTimer);

  getShadowRoot().appendChild(card);
  state.floatingCard = card;
  state._cardHideTimer = hideTimer;
  return card;
}

function buildScoreRing(score) {
  const wrap = document.createElement("div");
  wrap.className = "pp-score-ring";

  const r = 14; // radius
  const circ = 2 * Math.PI * r;
  const pct = score != null ? Math.max(0, Math.min(100, score)) : 0;
  const dash = (pct / 100) * circ;
  const color = score != null ? scoreColor(score) : "#475569";

  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 34 34");

  const track = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  track.setAttribute("class", "pp-ring-track");
  track.setAttribute("cx", "17"); track.setAttribute("cy", "17"); track.setAttribute("r", String(r));

  const fill = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  fill.setAttribute("class", "pp-ring-fill");
  fill.setAttribute("cx", "17"); fill.setAttribute("cy", "17"); fill.setAttribute("r", String(r));
  fill.setAttribute("stroke", color);
  fill.setAttribute("stroke-dasharray", `${dash} ${circ}`);
  fill.setAttribute("stroke-dashoffset", "0");

  svg.append(track, fill);

  const label = document.createElement("div");
  label.className = "pp-ring-label";
  label.textContent = score != null ? String(score) : "–";

  wrap.append(svg, label);
  return wrap;
}

export function updateFloatingCardScore(score) {
  if (!state.floatingCard) return;
  const ring = state.floatingCard.querySelector(".pp-score-ring");
  if (!ring) return;
  ring.replaceWith(buildScoreRing(score));
}

function fadeOutCard(card) {
  if (!card) return;
  card.classList.add("pp-card--hiding");
  setTimeout(() => { if (card.parentNode) card.remove(); if (state.floatingCard === card) state.floatingCard = null; }, 200);
}

export function cleanupFloatingCard() {
  if (state._cardHideTimer) clearTimeout(state._cardHideTimer);
  if (state.floatingCard) { state.floatingCard.remove(); state.floatingCard = null; }
}

// ── Score Panel ───────────────────────────────────────────────────────────────

let _scorePanelRef = null;

export function cleanupScorePanel() {
  if (_scorePanelRef) { _scorePanelRef.remove(); _scorePanelRef = null; }
}

export function toggleScorePanel(anchorEl, scoreResult) {
  if (_scorePanelRef) { cleanupScorePanel(); return; }
  if (!scoreResult) return;

  const panel = document.createElement("div");
  panel.className = "pp-score-panel";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", "Prompt score breakdown");

  // Header
  const header = document.createElement("div");
  header.className = "pp-score-panel-header";
  const titleGroup = document.createElement("div");
  const titleEl = document.createElement("div");
  titleEl.className = "pp-score-panel-title";
  titleEl.textContent = "Prompt Score";
  const scoreEl = document.createElement("div");
  scoreEl.className = "pp-score-overall";
  scoreEl.textContent = scoreResult.overall;
  const labelEl = document.createElement("div");
  labelEl.className = "pp-score-label";
  labelEl.textContent = scoreLabel(scoreResult.overall);
  titleGroup.append(titleEl);

  const rightGroup = document.createElement("div");
  rightGroup.style.cssText = "text-align:right;";
  rightGroup.append(scoreEl, labelEl);

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "pp-panel-close";
  closeBtn.textContent = "✕";
  closeBtn.setAttribute("aria-label", "Close score panel");
  closeBtn.addEventListener("click", cleanupScorePanel);

  header.append(titleGroup, rightGroup, closeBtn);

  // Score rows
  const body = document.createElement("div");
  body.className = "pp-score-body";

  const DIMS = [
    { key: "quality",    label: "Quality" },
    { key: "security",   label: "Security" },
    { key: "cost",       label: "Cost" },
    { key: "clarity",    label: "Clarity" },
    { key: "complexity", label: "Complexity" },
  ];

  DIMS.forEach(({ key, label }) => {
    const dim = scoreResult[key];
    if (!dim) return;
    const s = Math.max(0, Math.min(100, dim.score || 0));
    const color = scoreColor(s);

    const row = document.createElement("div");
    row.className = "pp-score-row";

    const name = document.createElement("div");
    name.className = "pp-score-dim-name";
    name.textContent = label;

    const track = document.createElement("div");
    track.className = "pp-score-bar-track";
    const fill = document.createElement("div");
    fill.className = "pp-score-bar-fill";
    fill.style.cssText = `width:${s}%; background:${color};`;
    track.appendChild(fill);

    const num = document.createElement("div");
    num.className = "pp-score-num";
    num.style.color = color;
    num.textContent = s;

    row.append(name, track, num);
    body.appendChild(row);

    if (dim.reason) {
      const reason = document.createElement("div");
      reason.className = "pp-score-reason";
      reason.textContent = dim.reason;
      body.appendChild(reason);
    }
  });

  // Footer
  const footer = document.createElement("div");
  footer.className = "pp-score-footer";
  const tokenChip = document.createElement("span");
  tokenChip.className = "pp-token-chip";
  tokenChip.innerHTML = `🪙 <strong>~${scoreResult.tokenEstimate}</strong>&nbsp;tokens`;
  const successEl = document.createElement("span");
  successEl.textContent = `~${scoreResult.estimatedSuccess}% success rate`;
  footer.append(tokenChip, successEl);

  panel.append(header, body, footer);

  // Position below anchor
  const rect = anchorEl ? anchorEl.getBoundingClientRect() : { bottom: 120, left: 20 };
  panel.style.cssText = `top:${Math.min(rect.bottom + 8, window.innerHeight - 420)}px; left:${Math.max(8, rect.left)}px;`;

  getShadowRoot().appendChild(panel);
  _scorePanelRef = panel;

  // Close on outside click
  const onOutside = (e) => {
    const host = document.getElementById("prompt-intelligence-root");
    if (host && host.contains(e.target)) return;
    cleanupScorePanel();
    document.removeEventListener("mousedown", onOutside, true);
  };
  setTimeout(() => document.addEventListener("mousedown", onOutside, true), 100);
}

// ── PII Warning Overlay ───────────────────────────────────────────────────────

let _piiWarningRef = null;
let _piiBackdropRef = null;

export function cleanupPiiWarning() {
  if (_piiWarningRef)  { _piiWarningRef.remove();  _piiWarningRef = null; }
  if (_piiBackdropRef) { _piiBackdropRef.remove(); _piiBackdropRef = null; }
}

/**
 * Show PII warning blocking overlay.
 * @param {{ findings: Finding[] }} piiResult
 * @param {{ onCancel, onIgnoreOnce, onAllowDomain }} callbacks
 */
export function showPiiWarning(piiResult, { onCancel, onIgnoreOnce, onAllowDomain } = {}) {
  cleanupPiiWarning();
  if (!piiResult?.hasSensitive) return;

  // Backdrop
  const backdrop = document.createElement("div");
  backdrop.className = "pp-pii-backdrop";
  getShadowRoot().appendChild(backdrop);
  _piiBackdropRef = backdrop;

  // Warning dialog
  const dialog = document.createElement("div");
  dialog.className = "pp-pii-warning";
  dialog.setAttribute("role", "alertdialog");
  dialog.setAttribute("aria-modal", "true");
  dialog.setAttribute("aria-label", "Sensitive data detected");

  // Header
  const header = document.createElement("div");
  header.className = "pp-pii-header";
  const iconEl = document.createElement("div");
  iconEl.className = "pp-pii-icon";
  iconEl.textContent = "🛡️";
  const headerText = document.createElement("div");
  const titleEl = document.createElement("div");
  titleEl.className = "pp-pii-title";
  titleEl.textContent = "Sensitive Data Detected";
  const subtitleEl = document.createElement("div");
  subtitleEl.className = "pp-pii-subtitle";
  subtitleEl.textContent = piiResult.summary || `${piiResult.findings.length} item(s) found`;
  headerText.append(titleEl, subtitleEl);
  header.append(iconEl, headerText);

  // Body
  const body = document.createElement("div");
  body.className = "pp-pii-body";

  const findingsList = document.createElement("div");
  findingsList.className = "pp-pii-findings";

  piiResult.findings.slice(0, 5).forEach((f) => {
    const row = document.createElement("div");
    row.className = "pp-pii-finding";
    const emoji = document.createElement("div");
    emoji.className = "pp-pii-finding-emoji";
    emoji.textContent = f.emoji;
    const label = document.createElement("div");
    label.className = "pp-pii-finding-label";
    label.textContent = f.label;
    const chip = document.createElement("div");
    chip.className = `pp-pii-finding-chip pp-pii-chip--${f.severity}`;
    chip.textContent = f.severity.toUpperCase();
    row.append(emoji, label, chip);
    findingsList.appendChild(row);
  });

  const actionsEl = document.createElement("div");
  actionsEl.className = "pp-pii-actions";

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "pp-pii-btn pp-pii-btn--cancel";
  cancelBtn.textContent = "Cancel";
  cancelBtn.setAttribute("aria-label", "Cancel — do not submit");
  cancelBtn.addEventListener("click", () => { cleanupPiiWarning(); if (onCancel) onCancel(); });

  const ignoreBtn = document.createElement("button");
  ignoreBtn.type = "button";
  ignoreBtn.className = "pp-pii-btn pp-pii-btn--ignore";
  ignoreBtn.textContent = "Send Anyway";
  ignoreBtn.setAttribute("aria-label", "Ignore warning and submit once");
  ignoreBtn.addEventListener("click", () => { cleanupPiiWarning(); if (onIgnoreOnce) onIgnoreOnce(); });

  actionsEl.append(cancelBtn, ignoreBtn);
  body.append(findingsList, actionsEl);

  const footerEl = document.createElement("div");
  footerEl.className = "pp-pii-footer";
  const allowBtn = document.createElement("button");
  allowBtn.type = "button";
  allowBtn.className = "pp-pii-btn pp-pii-btn--allow";
  allowBtn.textContent = `Always allow on ${window.location.hostname}`;
  allowBtn.addEventListener("click", () => { cleanupPiiWarning(); if (onAllowDomain) onAllowDomain(); });
  footerEl.appendChild(allowBtn);

  dialog.append(header, body, footerEl);
  getShadowRoot().appendChild(dialog);
  _piiWarningRef = dialog;

  // Keyboard trap
  cancelBtn.focus();
  const onKey = (e) => {
    if (e.key === "Escape") { cleanupPiiWarning(); if (onCancel) onCancel(); document.removeEventListener("keydown", onKey); }
  };
  document.addEventListener("keydown", onKey);
}

// ── Cost Panel ────────────────────────────────────────────────────────────────

let _costPanelRef = null;

export function cleanupCostPanel() {
  if (_costPanelRef) { _costPanelRef.remove(); _costPanelRef = null; }
}

export function toggleCostPanel(anchorEl, costEstimate) {
  if (_costPanelRef) { cleanupCostPanel(); return; }
  if (!costEstimate) return;

  const panel = document.createElement("div");
  panel.className = "pp-cost-panel";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", "Cost prediction");

  const header = document.createElement("div");
  header.className = "pp-cost-header";
  const titleGroup = document.createElement("div");
  const titleEl = document.createElement("div");
  titleEl.className = "pp-cost-title";
  titleEl.textContent = "💰 Cost Estimate";
  const disclaimer = document.createElement("div");
  disclaimer.className = "pp-cost-disclaimer";
  disclaimer.textContent = "Estimates only · prices as of July 2025";
  titleGroup.append(titleEl, disclaimer);
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "pp-panel-close";
  closeBtn.textContent = "✕";
  closeBtn.addEventListener("click", cleanupCostPanel);
  header.append(titleGroup, closeBtn);

  // Current provider
  const currentSection = document.createElement("div");
  currentSection.className = "pp-cost-current";
  const currentLabel = document.createElement("div");
  currentLabel.className = "pp-cost-current-label";
  currentLabel.textContent = "Current Site";
  const providerRow = document.createElement("div");
  providerRow.className = "pp-cost-provider-row";
  const provName = document.createElement("div");
  provName.className = "pp-cost-provider-name";
  provName.textContent = `${costEstimate.current.icon} ${costEstimate.current.label}`;
  const costVal = document.createElement("div");
  costVal.className = "pp-cost-value";
  costVal.textContent = costEstimate.current.formattedCost;
  providerRow.append(provName, costVal);
  const meta = document.createElement("div");
  meta.className = "pp-cost-meta";
  meta.textContent = `~${costEstimate.inputTokens} in · ~${costEstimate.outputTokens} out · ${costEstimate.estimatedLatency}`;
  currentSection.append(currentLabel, providerRow, meta);

  // Recommendation
  if (costEstimate.recommended) {
    const rec = costEstimate.recommended;
    const recEl = document.createElement("div");
    recEl.className = "pp-cost-recommend";
    recEl.textContent = `💡 Switch to ${rec.label} — save ${rec.savings}% (${rec.formattedCost}) with ${rec.qualityPct}% quality`;
    panel.appendChild(recEl);
  }

  // Alternatives
  const altsSection = document.createElement("div");
  altsSection.className = "pp-cost-alts";
  const altsLabel = document.createElement("div");
  altsLabel.className = "pp-cost-alts-label";
  altsLabel.textContent = "Alternatives";
  altsSection.appendChild(altsLabel);

  costEstimate.alternatives.slice(0, 3).forEach((alt) => {
    const row = document.createElement("div");
    row.className = "pp-cost-alt-row";
    const icon = document.createElement("div");
    icon.className = "pp-cost-alt-icon";
    icon.textContent = alt.icon;
    const name = document.createElement("div");
    name.className = "pp-cost-alt-name";
    name.textContent = alt.label;
    const price = document.createElement("div");
    price.className = "pp-cost-alt-price";
    price.textContent = alt.formattedCost;
    const savings = document.createElement("div");
    savings.className = "pp-cost-savings-badge";
    savings.textContent = alt.savings > 0 ? `−${alt.savings}%` : `+${Math.abs(alt.savings)}%`;
    if (alt.savings < 0) savings.style.background = "rgba(239,68,68,0.12)";
    row.append(icon, name, price, savings);
    altsSection.appendChild(row);
  });

  panel.append(header, currentSection, altsSection);

  const rect = anchorEl ? anchorEl.getBoundingClientRect() : { bottom: 120, left: 20 };
  panel.style.cssText = `top:${Math.min(rect.bottom + 8, window.innerHeight - 380)}px; left:${Math.max(8, Math.min(rect.left, window.innerWidth - 360))}px;`;

  getShadowRoot().appendChild(panel);
  _costPanelRef = panel;
}

// ── Rewrite Panel ─────────────────────────────────────────────────────────────

let _rewritePanelRef = null;

export function cleanupRewritePanel() {
  if (_rewritePanelRef) { _rewritePanelRef.remove(); _rewritePanelRef = null; }
}

export function toggleRewritePanel(anchorEl, { onPreset, onUndo, canUndo } = {}) {
  if (_rewritePanelRef) { cleanupRewritePanel(); return; }

  const panel = document.createElement("div");
  panel.className = "pp-rewrite-panel";
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", "Rewrite presets");

  const header = document.createElement("div");
  header.className = "pp-rewrite-header";
  const titleEl = document.createElement("span");
  titleEl.textContent = "✨ Rewrite As";
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "pp-panel-close";
  closeBtn.textContent = "✕";
  closeBtn.addEventListener("click", cleanupRewritePanel);
  header.append(titleEl, closeBtn);

  const grid = document.createElement("div");
  grid.className = "pp-preset-grid";
  grid.setAttribute("role", "group");
  grid.setAttribute("aria-label", "Rewrite presets");

  PRESETS.forEach(({ id, icon, name, desc }) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pp-preset-btn";
    btn.setAttribute("aria-label", `Rewrite as ${name}: ${desc}`);
    btn.setAttribute("data-preset", id);
    btn.innerHTML = `<span class="pp-preset-icon">${icon}</span><div><div class="pp-preset-name">${name}</div><div class="pp-preset-desc">${desc}</div></div>`;
    btn.addEventListener("click", () => {
      grid.querySelectorAll(".pp-preset-btn").forEach((b) => b.classList.remove("pp-preset--active"));
      btn.classList.add("pp-preset--active");
      if (onPreset) onPreset(id);
    });
    grid.appendChild(btn);
  });

  const undoBtn = document.createElement("button");
  undoBtn.type = "button";
  undoBtn.className = "pp-rewrite-undo";
  undoBtn.disabled = !canUndo;
  undoBtn.setAttribute("aria-label", "Undo last rewrite");
  undoBtn.innerHTML = "↩ Undo last rewrite";
  undoBtn.addEventListener("click", () => { if (onUndo) onUndo(); });

  panel.append(header, grid, undoBtn);

  const rect = anchorEl ? anchorEl.getBoundingClientRect() : { bottom: 120, left: 20 };
  panel.style.cssText = `top:${Math.min(rect.bottom + 8, window.innerHeight - 440)}px; left:${Math.max(8, Math.min(rect.left, window.innerWidth - 400))}px;`;

  getShadowRoot().appendChild(panel);
  _rewritePanelRef = panel;
}

