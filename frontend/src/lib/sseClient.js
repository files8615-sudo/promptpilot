export async function* readSseEvents(url, { headers = {}, signal } = {}) {
  const response = await fetch(url, {
    method: "GET",
    headers: {
      Accept: "text/event-stream",
      ...headers,
    },
    signal,
  });

  if (!response.ok || !response.body) {
    const text = await response.text().catch(() => "");
    throw new Error(`SSE request failed (${response.status}): ${text || "No stream body"}`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const parseBlock = (block) => {
    const event = { id: null, type: "message", data: "" };
    for (const rawLine of block.split(/\r?\n/)) {
      if (!rawLine || rawLine.startsWith(":")) {
        continue;
      }
      const separatorIndex = rawLine.indexOf(":");
      const field = separatorIndex === -1 ? rawLine : rawLine.slice(0, separatorIndex);
      const value = separatorIndex === -1 ? "" : rawLine.slice(separatorIndex + 1).trimStart();
      if (field === "id") event.id = value;
      if (field === "event") event.type = value || "message";
      if (field === "data") event.data = `${event.data}${event.data ? "\n" : ""}${value}`;
    }
    return event;
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }

      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() || "";

      for (const block of blocks) {
        const event = parseBlock(block);
        if (!event.data) {
          continue;
        }

        let payload = null;
        try {
          payload = JSON.parse(event.data);
        } catch {
          payload = { raw: event.data };
        }

        yield {
          id: event.id !== null ? Number(event.id) : null,
          type: event.type,
          payload,
        };
      }
    }
  } finally {
    try {
      reader.releaseLock();
    } catch {
      // ignore
    }
  }
}

export function getSseBackoffDelay(attempt, baseMs = 300, maxMs = 5000) {
  const exponent = Math.max(0, attempt);
  const jitter = 0.75 + Math.random() * 0.5;
  return Math.min(maxMs, Math.round(baseMs * (2 ** exponent) * jitter));
}
