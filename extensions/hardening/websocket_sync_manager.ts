/**
 * extensions/hardening/websocket_sync_manager.ts
 * ==============================================
 * Orchestrates resilient WebSocket connections with exponential backoff,
 * jitter, ping/pong state detection, and sleep/wake recovery.
 */

import { TokenLifecycleManager } from './token_lifecycle_manager';

export interface SyncManagerOptions {
    url: string;
    pingIntervalMs?: number;
    maxBackoffMs?: number;
    baseBackoffMs?: number;
}

export class WebSocketSyncManager {
    private ws: WebSocket | null = null;
    private options: Required<SyncManagerOptions>;
    private tokenManager: TokenLifecycleManager;
    
    private reconnectAttempt: number = 0;
    private isManuallyClosed: boolean = false;
    private pingTimer: ReturnType<typeof setInterval> | null = null;
    private pongTimeout: ReturnType<typeof setTimeout> | null = null;

    // Buffer for messages when offline
    private offlineBuffer: string[] = [];

    // Callbacks
    public onMessage: (data: any) => void = () => {};
    public onStateChange: (state: 'connecting' | 'connected' | 'reconnecting' | 'offline') => void = () => {};

    constructor(tokenManager: TokenLifecycleManager, options: SyncManagerOptions) {
        this.tokenManager = tokenManager;
        this.options = {
            url: options.url,
            pingIntervalMs: options.pingIntervalMs || 30000,
            maxBackoffMs: options.maxBackoffMs || 60000,
            baseBackoffMs: options.baseBackoffMs || 1000,
        };
    }

    public async connect(): Promise<void> {
        this.isManuallyClosed = false;
        if (this.ws?.readyState === WebSocket.OPEN) return;

        this.onStateChange(this.reconnectAttempt > 0 ? 'reconnecting' : 'connecting');

        const token = await this.tokenManager.getValidAccessToken();
        if (!token) {
            this.onStateChange('offline');
            throw new Error('Authentication required');
        }

        const wsUrl = new URL(this.options.url);
        wsUrl.searchParams.set('token', token);

        this.ws = new WebSocket(wsUrl.toString());
        
        this.ws.onopen = this.handleOpen.bind(this);
        this.ws.onclose = this.handleClose.bind(this);
        this.ws.onerror = this.handleError.bind(this);
        this.ws.onmessage = this.handleMessage.bind(this);
    }

    public disconnect(): void {
        this.isManuallyClosed = true;
        this.clearTimers();
        if (this.ws) {
            this.ws.close(1000, 'Intentional disconnect');
            this.ws = null;
        }
        this.onStateChange('offline');
    }

    public send(payload: any): void {
        const data = JSON.stringify(payload);
        if (this.ws?.readyState === WebSocket.OPEN) {
            this.ws.send(data);
        } else {
            // Buffer offline messages for replay recovery
            this.offlineBuffer.push(data);
        }
    }

    private handleOpen() {
        this.reconnectAttempt = 0;
        this.onStateChange('connected');
        this.startHeartbeat();
        this.flushBuffer();
    }

    private handleClose(event: CloseEvent) {
        this.clearTimers();
        this.ws = null;

        if (this.isManuallyClosed) return;

        // 4001: Unauthorized (token expired during connection)
        if (event.code === 4001) {
            this.tokenManager.getValidAccessToken()
                .then(() => this.scheduleReconnect())
                .catch(() => this.onStateChange('offline'));
        } else {
            this.scheduleReconnect();
        }
    }

    private handleError(error: Event) {
        // Logging is handled by extension diagnostics telemetry
    }

    private handleMessage(event: MessageEvent) {
        if (event.data === 'pong') {
            if (this.pongTimeout) clearTimeout(this.pongTimeout);
            return;
        }
        try {
            this.onMessage(JSON.parse(event.data));
        } catch (e) {
            // Ignore parse errors on raw messages
        }
    }

    private scheduleReconnect() {
        this.onStateChange('reconnecting');
        
        // Exponential backoff with full jitter to prevent reconnect storms
        const maxWait = Math.min(
            this.options.maxBackoffMs,
            this.options.baseBackoffMs * Math.pow(2, this.reconnectAttempt)
        );
        const jitterWait = Math.random() * maxWait;
        
        this.reconnectAttempt++;
        setTimeout(() => this.connect(), jitterWait);
    }

    private startHeartbeat() {
        this.clearTimers();
        this.pingTimer = setInterval(() => {
            if (this.ws?.readyState === WebSocket.OPEN) {
                this.ws.send('ping');
                this.pongTimeout = setTimeout(() => {
                    // Dead connection detected (e.g. laptop went to sleep)
                    this.ws?.close(4000, 'Ping timeout');
                }, 5000);
            }
        }, this.options.pingIntervalMs);
    }

    private clearTimers() {
        if (this.pingTimer) clearInterval(this.pingTimer);
        if (this.pongTimeout) clearTimeout(this.pongTimeout);
    }

    private flushBuffer() {
        while (this.offlineBuffer.length > 0 && this.ws?.readyState === WebSocket.OPEN) {
            const msg = this.offlineBuffer.shift();
            if (msg) this.ws.send(msg);
        }
    }
}
