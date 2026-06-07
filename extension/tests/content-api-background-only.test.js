import { beforeEach, describe, expect, it, vi } from "vitest";

function createChromeRuntimeMock(handlers = {}) {
  const listeners = [];

  const runtime = {
    lastError: null,
    onMessage: {
      addListener: vi.fn((listener) => {
        listeners.push(listener);
      }),
      removeListener: vi.fn((listener) => {
        const idx = listeners.indexOf(listener);
        if (idx >= 0) listeners.splice(idx, 1);
      }),
    },
    sendMessage: vi.fn((message, callback) => {
      const handler = handlers[message.type];
      if (!handler) {
        callback?.({ ok: false, error: `No mock handler for ${message.type}` });
        return;
      }
      Promise.resolve()
        .then(() => handler(message, { emit }))
        .then((data) => callback?.({ ok: true, data }))
        .catch((error) => callback?.({ ok: false, error: String(error?.message || error) }));
    }),
  };

  function emit(message) {
    for (const listener of [...listeners]) {
      listener(message);
    }
  }

  return { chrome: { runtime }, emit, listeners };
}

describe("content api background-only transport", () => {
  beforeEach(() => {
    vi.resetModules();
    vi.restoreAllMocks();
    globalThis.fetch = vi.fn(() => {
      throw new Error("content script must not call fetch directly");
    });
    globalThis.WebSocket = vi.fn(() => {
      throw new Error("content script must not open WebSocket directly");
    });
  });

  it("routes live suggestions via background runtime messaging", async () => {
    const runtimeMock = createChromeRuntimeMock({
      "v1.suggest": async () => ({ suggestions: ["Use bullet points", "Set output format"] }),
    });
    globalThis.chrome = runtimeMock.chrome;

    const { state } = await import("../src/content/state.js");
    const { requestLiveSuggestions } = await import("../src/content/api.js");

    state.uiMode = "pro";
    state.forceUiRequirements = false;
    state.suggestionRequestVersion = 1;

    const suggestions = await requestLiveSuggestions("improve this prompt", 1, "", "", false);

    expect(suggestions).toEqual(["Use bullet points", "Set output format"]);
    expect(runtimeMock.chrome.runtime.sendMessage).toHaveBeenCalledTimes(1);
    expect(runtimeMock.chrome.runtime.sendMessage.mock.calls[0][0].type).toBe("v1.suggest");
    expect(globalThis.fetch).not.toHaveBeenCalled();
    expect(globalThis.WebSocket).not.toHaveBeenCalled();
  });

  it("streams optimization using background events without direct fetch/websocket", async () => {
    const runtimeMock = createChromeRuntimeMock({
      "v2.analyze.stream": async (_message, { emit }) => {
        setTimeout(() => {
          emit({
            type: "v2.analyze.event",
            jobId: "job-123",
            payload: {
              event_id: 0,
              type: "analysis",
              analysis: { complexity_level: "advanced", task_type: "analysis" },
              mode_compliance: { compliance_score: 9 },
            },
          });
          emit({
            type: "v2.analyze.event",
            jobId: "job-123",
            payload: { event_id: 1, type: "chunk", delta: "Optimized " },
          });
          emit({
            type: "v2.analyze.event",
            jobId: "job-123",
            payload: {
              event_id: 2,
              status: "completed",
              result: {
                best_prompt: "prompt",
                analysis: { task_type: "analysis" },
                mode_compliance: { compliance_score: 9 },
              },
            },
          });
        }, 0);
        return { job_id: "job-123" };
      },
    });
    globalThis.chrome = runtimeMock.chrome;

    const { state } = await import("../src/content/state.js");
    const { requestOptimizationStream } = await import("../src/content/api.js");

    state.uiMode = "pro";
    state.forceUiRequirements = false;
    state.lastStreamEventId = -1;

    const chunks = [];
    const analyses = [];
    const result = await requestOptimizationStream(
      "make this better",
      (delta) => chunks.push(delta),
      (analysis) => analyses.push(analysis),
      false
    );

    expect(result.taskType).toBe("analysis");
    expect(chunks.join("")).toContain("Optimized");
    expect(analyses.length).toBeGreaterThan(0);
    expect(runtimeMock.chrome.runtime.sendMessage.mock.calls[0][0].type).toBe("v2.analyze.stream");
    expect(globalThis.WebSocket).not.toHaveBeenCalled();
  });

  it("deduplicates stream events based on event_id", async () => {
    const runtimeMock = createChromeRuntimeMock({
      "v2.analyze.stream": async (_message, { emit }) => {
        setTimeout(() => {
          // Event 0
          emit({ type: "v2.analyze.event", jobId: "job-dedup", payload: { event_id: 0, type: "chunk", delta: "Hello " } });
          // Duplicate Event 0
          emit({ type: "v2.analyze.event", jobId: "job-dedup", payload: { event_id: 0, type: "chunk", delta: "Hello " } });
          // Event 1
          emit({ type: "v2.analyze.event", jobId: "job-dedup", payload: { event_id: 1, type: "chunk", delta: "World" } });
          // Completion
          emit({ type: "v2.analyze.event", jobId: "job-dedup", payload: { event_id: 2, status: "completed", result: { best_prompt: "Hello World" } } });
        }, 0);
        return { job_id: "job-dedup" };
      },
    });
    globalThis.chrome = runtimeMock.chrome;

    const { state } = await import("../src/content/state.js");
    const { requestOptimizationStream } = await import("../src/content/api.js");

    state.lastStreamEventId = -1;

    const chunks = [];
    await requestOptimizationStream("test", (delta) => chunks.push(delta), () => {}, false);

    // The duplicate "Hello " delta should be ignored, leaving only 2 unique chunks before completion provides best_prompt
    // Completion sends best_prompt as final chunk: "Hello World"
    expect(chunks).toEqual(["Hello ", "World", "Hello World"]);
  });

  it("handles broken stream and rejects cleanly", async () => {
    const runtimeMock = createChromeRuntimeMock({
      "v2.analyze.stream": async (_message, { emit }) => {
        setTimeout(() => {
          emit({ type: "v2.analyze.event", jobId: "job-fail", payload: { status: "failed", error: "Stream unexpectedly closed" } });
        }, 0);
        return { job_id: "job-fail" };
      },
    });
    globalThis.chrome = runtimeMock.chrome;

    const { state } = await import("../src/content/state.js");
    const { requestOptimizationStream } = await import("../src/content/api.js");

    await expect(requestOptimizationStream("test", () => {}, () => {}, false)).rejects.toThrow("Stream unexpectedly closed");
  });
});
