import { API_BASE_URL, SESSION_KEY, SITE_TOGGLE_KEY, FORCE_UI_REQUIREMENTS_KEY, DEFAULT_MODEL_NAME, DEFAULT_MODEL_PROVIDER } from "./config";
import { state, setExtensionContextInvalidated } from "./state";
import { isContextInvalidatedMessage, maybeInjectUiRequirements } from "./utils";
import { storageGet, storageSet } from "../browser";

const ENABLE_V2_JOB_FALLBACK = (import.meta.env.VITE_ENABLE_V2_JOBS || "1") !== "0";
const ENABLE_V2_JOB_STREAM = (import.meta.env.VITE_ENABLE_V2_STREAM || "1") !== "0";

function sendBackgroundMessage(message) {
  if (typeof chrome === "undefined" || !chrome.runtime?.sendMessage) {
    throw new Error("Background messaging unavailable");
  }
  return new Promise((resolve, reject) => {
    try {
      chrome.runtime.sendMessage(message, (response) => {
        const err = chrome.runtime.lastError;
        if (err) {
          reject(new Error(err.message || "Background message failed"));
          return;
        }
        if (!response?.ok) {
          reject(new Error(response?.error || "Background request failed"));
          return;
        }
        resolve(response.data);
      });
    } catch (error) {
      reject(error);
    }
  });
}

/**
 * Retry wrapper with exponential backoff for transient background-channel errors.
 */
async function sendBackgroundMessageWithRetry(message, maxRetries = 3) {
  let lastErr;
  for (let attempt = 0; attempt < maxRetries; attempt++) {
    try {
      return await sendBackgroundMessage(message);
    } catch (err) {
      lastErr = err;
      const msg = String(err?.message || "");
      const isTransient =
        msg.includes("disconnected") ||
        msg.includes("Extension context invalidated") ||
        msg.includes("message port closed");
      if (!isTransient || attempt === maxRetries - 1) throw err;
      await new Promise((r) => setTimeout(r, 300 * 2 ** attempt));
    }
  }
  throw lastErr;
}

function mapOptimizationResult(result) {
  return {
    taskType: result?.analysis?.task_type || "unknown",
    bestPrompt: result?.best_prompt || "",
    analysis: result?.analysis || {},
    mode_compliance: result?.mode_compliance || null,
    compression_report: result?.compression_report || null,
    predictability_report: result?.predictability_report || null,
    debugger_report: result?.debugger_report || null,
  };
}

export async function getSession() {
  if (state.extensionContextInvalidated) return null;
  try {
    const result = await storageGet([SESSION_KEY]);
    const session = result?.[SESSION_KEY];
    if (!session || typeof session !== "object") return null;
    // Validate token expiry — reject stale sessions early
    const token = session.access_token;
    if (token) {
      try {
        const payload = JSON.parse(atob(token.split(".")[1]));
        if (payload.exp && payload.exp * 1000 < Date.now()) {
          console.warn("Session token expired. Please re-login.");
          return null;
        }
      } catch { /* malformed token — let the API reject it */ }
    }
    return session;
  } catch (e) {
    if (isContextInvalidatedMessage(String(e?.message || ""))) setExtensionContextInvalidated();
    return null;
  }
}

export async function getDisabledHosts() {
  if (state.extensionContextInvalidated) return [];
  try {
    const result = await storageGet([SITE_TOGGLE_KEY]);
    const hosts = result?.[SITE_TOGGLE_KEY];
    return Array.isArray(hosts) ? hosts : [];
  } catch (e) {
    if (isContextInvalidatedMessage(String(e?.message || ""))) setExtensionContextInvalidated();
    return [];
  }
}

export async function setDisabledHosts(hosts) {
  if (state.extensionContextInvalidated) return;
  try {
    await storageSet({ [SITE_TOGGLE_KEY]: hosts });
  } catch (e) {
    if (isContextInvalidatedMessage(String(e?.message || ""))) setExtensionContextInvalidated();
  }
}

export async function getForceUiRequirementsPreference() {
  if (state.extensionContextInvalidated) return false;
  try {
    const result = await storageGet([FORCE_UI_REQUIREMENTS_KEY]);
    return Boolean(result?.[FORCE_UI_REQUIREMENTS_KEY]);
  } catch (e) {
    if (isContextInvalidatedMessage(String(e?.message || ""))) setExtensionContextInvalidated();
    return false;
  }
}

export async function setForceUiRequirementsPreference(value) {
  if (state.extensionContextInvalidated) return;
  try {
    await storageSet({ [FORCE_UI_REQUIREMENTS_KEY]: Boolean(value) });
  } catch (e) {
    if (isContextInvalidatedMessage(String(e?.message || ""))) setExtensionContextInvalidated();
  }
}

export async function getBooleanSetting(key) {
  if (state.extensionContextInvalidated) return false;
  try {
    const result = await storageGet([key]);
    return Boolean(result?.[key]);
  } catch (e) {
    if (isContextInvalidatedMessage(String(e?.message || ""))) setExtensionContextInvalidated();
    return false;
  }
}


/**
 * Maps WebSocket/fetch failures to actionable copy when the backend is down or unreachable.
 */
export function userFacingOptimizationError(err) {
  const raw = String(err?.message ?? err ?? "");
  const lower = raw.toLowerCase();
  const networkLike =
    lower.includes("failed to fetch") ||
    lower.includes("networkerror") ||
    lower.includes("connection refused") ||
    lower.includes("load failed") ||
    lower.includes("unable to connect") ||
    lower.includes("network request failed") ||
    (lower.includes("websocket") && lower.includes("failed")) ||
    lower.includes("timed out");

  if (networkLike || raw === "[object event]") {
    return (
      "Cannot reach the Prompt Intelligence API at " +
      API_BASE_URL +
      ". Start the backend (project root): python api.py — or: uvicorn api:app --host 127.0.0.1 --port 8000. " +
      "Then reload this page. The /backend-api/… errors in the console come from the chat site, not this extension."
    );
  }

  if (raw.trim()) {
    return `Could not optimize: ${raw.slice(0, 280)}`;
  }
  return "Optimization failed. Check the API URL in extension/.env (VITE_API_BASE_URL) and that the server is running.";
}

export async function requestLiveSuggestions(text, requestVersion, tone, format, bypassCache = false) {
  const payload = {
    text,
    model_provider: DEFAULT_MODEL_PROVIDER,
    model_name: DEFAULT_MODEL_NAME,
    force_ui_requirements: state.forceUiRequirements,
    tone: tone || "",
    output_format: format || "",
    target_mode: state.uiMode || "auto",
    bypass_cache: bypassCache
  };

  const data = await sendBackgroundMessageWithRetry({ type: "v1.suggest", payload });
  if (requestVersion !== state.suggestionRequestVersion) return null;
  return Array.isArray(data?.suggestions) ? data.suggestions : [];
}

export async function requestOptimizationStream(rawPrompt, onChunk, onAnalysis, bypassCache = false) {
  if (!ENABLE_V2_JOB_STREAM) {
    throw new Error("V2 stream is disabled");
  }

  const upgradedPrompt = maybeInjectUiRequirements(rawPrompt, state.forceUiRequirements);
  const payload = {
    raw_prompt: upgradedPrompt,
    audience: "",
    output_format: "",
    tone: "",
    domain: "",
    model_provider: DEFAULT_MODEL_PROVIDER,
    model_name: DEFAULT_MODEL_NAME,
    force_ui_requirements: state.forceUiRequirements,
    target_mode: state.uiMode || "auto",
    bypass_cache: bypassCache,
    enable_optimization: true,
    compression_enabled: true,
    target_reduction_pct: 35,
    auto_fix_mode: false,
    debug_mode: false,
  };

  const result = await new Promise((resolve, reject) => {
    let activeJobId = null;
    let settled = false;

    const cleanup = () => {
      if (typeof chrome !== "undefined" && chrome.runtime?.onMessage && onRuntimeMessage) {
        chrome.runtime.onMessage.removeListener(onRuntimeMessage);
      }
    };

    const finishResolve = (value) => {
      if (settled) return;
      settled = true;
      cleanup();
      resolve(value);
    };

    const finishReject = (err) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(err);
    };

    const onRuntimeMessage = (message, sender) => {
      // Security check to avoid injected iframe spoofing
      if (typeof chrome !== 'undefined' && chrome.runtime?.id && sender?.id !== chrome.runtime.id) {
        return;
      }
      if (!message || message.type !== "v2.analyze.event") return;
      if (!activeJobId || message.jobId !== activeJobId) return;
      const payload = message.payload || {};
      const eventId = Number(payload.event_id ?? payload.eventId ?? -1);

      if (Number.isFinite(eventId) && eventId >= 0) {
        if (eventId <= state.lastStreamEventId) return;
        state.lastStreamEventId = eventId;
      }

      if (payload.type === "chunk") {
        onChunk(payload.delta || "");
        return;
      }

      if (payload.type === "analysis") {
        const analysis = payload.analysis || {};
        if (onAnalysis) {
          onAnalysis({
            complexity: analysis.complexity_level,
            taskType: analysis.task_type,
            levelBadge: analysis.level_badge,
            levelLabel: analysis.level_label,
            suggestedMode: analysis.suggested_mode,
            modeCompliance: payload.mode_compliance || null,
            predictabilityReport: payload.predictability_report || null,
            compressionReport: payload.compression_report || null,
          });
        }
        return;
      }

      if (payload.status === "queued" || payload.status === "running") {
        if (onAnalysis) {
          onAnalysis({
            complexity: state.detectedComplexityLevel || "basic",
            taskType: "in_progress",
            levelBadge: state.detectedLevelBadge || "",
            levelLabel: payload.status === "queued" ? "Queued" : "Running",
            suggestedMode: state.uiMode || "auto",
            modeCompliance: null,
            predictabilityReport: null,
            compressionReport: null,
          });
        }
        return;
      }

      if (payload.status === "failed") {
        state.lastStreamEventId = -1;
        finishReject(new Error(payload.error || "Background stream failed"));
        return;
      }

      if (payload.status === "completed" && payload.result) {
        const analysis = payload.result.analysis || {};
        if (onAnalysis) {
          onAnalysis({
            complexity: analysis.complexity_level,
            taskType: analysis.task_type,
            levelBadge: analysis.level_badge,
            levelLabel: analysis.level_label,
            suggestedMode: analysis.suggested_mode,
            modeCompliance: payload.result.mode_compliance || null,
            predictabilityReport: payload.result.predictability_report || null,
            compressionReport: payload.result.compression_report || null,
          });
        }
        onChunk(payload.result.best_prompt || "");
        state.lastStreamEventId = -1;
        finishResolve({
          taskType: analysis.task_type || "unknown",
          modeCompliance: payload.result.mode_compliance || null,
          predictabilityReport: payload.result.predictability_report || null,
          compressionReport: payload.result.compression_report || null,
          debuggerReport: payload.result.debugger_report || null,
        });
      }
    };

    if (typeof chrome === "undefined" || !chrome.runtime?.onMessage) {
      finishReject(new Error("Background message channel unavailable"));
      return;
    }

    chrome.runtime.onMessage.addListener(onRuntimeMessage);

    sendBackgroundMessage({ type: "v2.analyze.stream", payload })
      .then((accepted) => {
        activeJobId = accepted?.job_id;
        state.lastStreamEventId = -1;
        if (!activeJobId) {
          finishReject(new Error("Missing job id from background stream"));
        }
      })
      .catch((err) => finishReject(err));
  });

  return result;
}

export async function fallbackRequestOptimization(rawPrompt, bypassCache = false) {
  const upgradedPrompt = maybeInjectUiRequirements(rawPrompt, state.forceUiRequirements);
  const body = {
    raw_prompt: upgradedPrompt,
    audience: "",
    output_format: "",
    tone: "",
    domain: "",
    model_provider: DEFAULT_MODEL_PROVIDER,
    model_name: DEFAULT_MODEL_NAME,
    force_ui_requirements: state.forceUiRequirements,
    target_mode: state.uiMode || "auto",
    bypass_cache: bypassCache,
    enable_optimization: true,
    compression_enabled: true,
    target_reduction_pct: 35,
    auto_fix_mode: true,
    debug_mode: true,
  };

  try {
    const direct = await sendBackgroundMessageWithRetry({ type: "v1.analyze.direct", payload: body });
    return mapOptimizationResult(direct);
  } catch {
    // Fall through to queued fallback.
  }

  if (ENABLE_V2_JOB_FALLBACK) {
    const accepted = await sendBackgroundMessageWithRetry({ type: "v2.analyze.enqueue", payload: body });
    const status = await sendBackgroundMessageWithRetry({ type: "v2.analyze.await", jobId: accepted?.job_id });
    if (status?.status === "completed" && status?.result) {
      return mapOptimizationResult(status.result);
    }
  }

  throw new Error("Optimization fallback disabled");
}
