/**
 * Architectural Principle: Frontend Decoupling
 * 
 * Dashboards and telemetry visualizations MUST NEVER block core routing.
 * This wrapper ensures that if the telemetry backend or websocket cluster dies,
 * the UI degrades gracefully without throwing unhandled exceptions or crashing the user's session.
 */

export class SafeTelemetry {
  static async fetchWithTimeout<T>(url: string, timeoutMs: number = 2000, fallback: T): Promise<T> {
    const controller = new AbortController();
    const id = setTimeout(() => controller.abort(), timeoutMs);

    try {
      const response = await fetch(url, { signal: controller.signal });
      clearTimeout(id);
      
      if (!response.ok) {
        console.warn(`[SafeTelemetry] Non-200 response from ${url}. Using fallback.`);
        return fallback;
      }
      
      return await response.json() as T;
    } catch (err) {
      clearTimeout(id);
      console.warn(`[SafeTelemetry] Connection failed or timed out for ${url}. Using fallback.`);
      return fallback; // Graceful degradation.
    }
  }

  static createResilientWebSocket(url: string, onMessage: (data: any) => void) {
    try {
      const ws = new WebSocket(url);
      
      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          onMessage(data);
        } catch (e) {
          console.warn('[SafeTelemetry] Failed to parse websocket payload.');
        }
      };

      ws.onerror = (err) => {
        // Do NOT throw. The dashboard just becomes stale, which is acceptable.
        console.warn('[SafeTelemetry] WebSocket error. Dashboard may be stale.', err);
      };

      return ws;
    } catch (err) {
      console.error('[SafeTelemetry] Failed to initialize WebSocket. Continuing without real-time updates.');
      return null;
    }
  }
}
