/**
 * extensions/hardening/extension_recovery_engine.ts
 * =================================================
 * Orchestrates offline-safe operations, request deduplication,
 * and crash-recovery snapshots for the VS Code/Browser extension.
 */

import { v4 as uuidv4 } from 'uuid';

export interface RecoveryEngineConfig {
    storageKey: string;
    maxQueueSize: number;
    storageProvider: {
        get(key: string): Promise<string | null>;
        set(key: string, value: string): Promise<void>;
    };
}

export interface QueuedRequest {
    id: string; // Idempotency key
    url: string;
    method: string;
    body: any;
    timestamp: number;
    retryCount: number;
}

export class ExtensionRecoveryEngine {
    private queue: QueuedRequest[] = [];
    private config: RecoveryEngineConfig;
    private isProcessing: boolean = false;

    constructor(config: RecoveryEngineConfig) {
        this.config = config;
    }

    /**
     * Bootstraps the recovery engine by loading offline snapshots from storage.
     * Should be called on extension activate/startup.
     */
    public async initialize(): Promise<void> {
        const snapshot = await this.config.storageProvider.get(this.config.storageKey);
        if (snapshot) {
            try {
                this.queue = JSON.parse(snapshot);
                // Purge requests older than 24 hours
                const cutoff = Date.now() - (24 * 60 * 60 * 1000);
                this.queue = this.queue.filter(req => req.timestamp > cutoff);
            } catch (e) {
                this.queue = [];
            }
        }
    }

    /**
     * Executes a fetch request with replay-safety.
     * If offline, queues the request to storage and returns a 202-like promise.
     */
    public async fetchWithRecovery(url: string, method: string, body: any): Promise<any> {
        const idempotencyKey = uuidv4();
        
        const request: QueuedRequest = {
            id: idempotencyKey,
            url,
            method,
            body,
            timestamp: Date.now(),
            retryCount: 0
        };

        if (!navigator.onLine) {
            await this.enqueue(request);
            return { status: 'queued', requestId: idempotencyKey };
        }

        try {
            return await this.executeRequest(request);
        } catch (error) {
            // Network error -> Queue for retry
            if (this.isNetworkError(error)) {
                await this.enqueue(request);
                return { status: 'queued_for_retry', requestId: idempotencyKey };
            }
            throw error;
        }
    }

    /**
     * Drains the offline queue. Call this on 'online' event or reconnect.
     */
    public async processQueue(getValidToken: () => Promise<string | null>): Promise<void> {
        if (this.isProcessing || this.queue.length === 0 || !navigator.onLine) return;
        this.isProcessing = true;

        const token = await getValidToken();
        if (!token) {
            this.isProcessing = false;
            return;
        }

        const toProcess = [...this.queue];
        this.queue = []; // Optimistically clear queue, failures get re-queued

        for (const req of toProcess) {
            try {
                await this.executeRequest(req, token);
            } catch (error) {
                if (this.isNetworkError(error)) {
                    req.retryCount++;
                    if (req.retryCount < 5) {
                        this.queue.push(req);
                    }
                }
                // 4xx/5xx errors are dropped, not retried endlessly
            }
        }

        await this.persistSnapshot();
        this.isProcessing = false;
    }

    private async enqueue(request: QueuedRequest): Promise<void> {
        this.queue.push(request);
        if (this.queue.length > this.config.maxQueueSize) {
            this.queue.shift(); // Evict oldest
        }
        await this.persistSnapshot();
    }

    private async executeRequest(req: QueuedRequest, token?: string): Promise<any> {
        const headers: Record<string, string> = {
            'Content-Type': 'application/json',
            'Idempotency-Key': req.id, // Enforces replay-safety on backend
        };
        
        if (token) headers['Authorization'] = `Bearer ${token}`;

        const response = await fetch(req.url, {
            method: req.method,
            headers,
            body: JSON.stringify(req.body)
        });

        if (!response.ok) throw new Error(`HTTP Error: ${response.status}`);
        return response.json();
    }

    private async persistSnapshot(): Promise<void> {
        await this.config.storageProvider.set(
            this.config.storageKey, 
            JSON.stringify(this.queue)
        );
    }

    private isNetworkError(error: any): boolean {
        return error instanceof TypeError && error.message === 'Failed to fetch';
    }
}
