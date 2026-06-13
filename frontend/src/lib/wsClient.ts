export class WebSocketClient {
  private url: string;
  private ws: WebSocket | null = null;
  private listeners: Map<string, Array<(payload: any) => void>> = new Map();
  private reconnectAttempts = 0;
  private maxReconnectAttempts = 5;
  private baseDelay = 1000;

  constructor(url: string) {
    this.url = url;
  }

  public connect(token: string) {
    if (this.ws?.readyState === WebSocket.OPEN) return;

    this.ws = new WebSocket(`${this.url}?token=${token}`);

    this.ws.onopen = () => {
      console.log(`Connected to WS: ${this.url}`);
      this.reconnectAttempts = 0;
    };

    this.ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        const { event_type, payload } = data;
        
        if (event_type && this.listeners.has(event_type)) {
          this.listeners.get(event_type)!.forEach(fn => fn(payload));
        }
      } catch (err) {
        console.error("Failed to parse WS message", err);
      }
    };

    this.ws.onclose = () => {
      this.ws = null;
      this.attemptReconnect(token);
    };

    this.ws.onerror = (err) => {
      console.error("WS error", err);
    };
  }

  private attemptReconnect(token: string) {
    if (this.reconnectAttempts >= this.maxReconnectAttempts) {
      console.error("Max WS reconnect attempts reached.");
      return;
    }

    const delay = this.baseDelay * Math.pow(2, this.reconnectAttempts) + Math.random() * 1000;
    this.reconnectAttempts++;

    setTimeout(() => {
      console.log(`Reconnecting to WS (attempt ${this.reconnectAttempts})...`);
      this.connect(token);
    }, delay);
  }

  public on(eventType: string, callback: (payload: any) => void) {
    if (!this.listeners.has(eventType)) {
      this.listeners.set(eventType, []);
    }
    this.listeners.get(eventType)!.push(callback);
  }

  public off(eventType: string, callback: (payload: any) => void) {
    if (!this.listeners.has(eventType)) return;
    const filtered = this.listeners.get(eventType)!.filter(cb => cb !== callback);
    this.listeners.set(eventType, filtered);
  }

  public disconnect() {
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
  }
}

// Singleton instances
export const insightsWs = new WebSocketClient("ws://localhost:8000/ws/insights");
export const billingWs = new WebSocketClient("ws://localhost:8000/ws/billing");
