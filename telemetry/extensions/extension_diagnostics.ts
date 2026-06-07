/**
 * telemetry/extensions/extension_diagnostics.ts
 * =============================================
 * Aggregates extension health telemetry (crash reports, offline duration, 
 * disconnect storms) and batches to the /api/v1/telemetry/ingest endpoint.
 */

export interface TelemetryPayload {
    ext_type: 'vscode' | 'browser';
    version: string;
    events: TelemetryEvent[];
}

export interface TelemetryEvent {
    type: 'auth_failure' | 'disconnect_storm' | 'offline_duration' | 'crash_report';
    timestamp: number;
    data: any;
}

export class ExtensionDiagnostics {
    private buffer: TelemetryEvent[] = [];
    private flushInterval: number = 60000; // 1 minute
    private timer: ReturnType<typeof setInterval> | null = null;
    private extType: 'vscode' | 'browser';
    private version: string;
    private endpoint: string;

    constructor(extType: 'vscode' | 'browser', version: string, endpoint: string) {
        this.extType = extType;
        this.version = version;
        this.endpoint = endpoint;
    }

    public start(): void {
        this.timer = setInterval(() => this.flush(), this.flushInterval);
    }

    public stop(): void {
        if (this.timer) clearInterval(this.timer);
        this.flush(); // Attempt final flush
    }

    public reportAuthFailure(reason: string): void {
        this.buffer.push({
            type: 'auth_failure',
            timestamp: Date.now(),
            data: { reason }
        });
    }

    public reportDisconnectStorm(attempts: number, durationMs: number): void {
        this.buffer.push({
            type: 'disconnect_storm',
            timestamp: Date.now(),
            data: { attempts, durationMs }
        });
    }

    public reportOfflineDuration(durationMs: number): void {
        this.buffer.push({
            type: 'offline_duration',
            timestamp: Date.now(),
            data: { durationMs }
        });
    }

    public reportCrash(errorStack: string): void {
        this.buffer.push({
            type: 'crash_report',
            timestamp: Date.now(),
            data: { stack: errorStack.substring(0, 500) }
        });
        this.flush(); // Immediate flush for crashes
    }

    private async flush(): Promise<void> {
        if (this.buffer.length === 0 || !navigator.onLine) return;

        const payload: TelemetryPayload = {
            ext_type: this.extType,
            version: this.version,
            events: [...this.buffer]
        };

        this.buffer = []; // Clear optimistically

        try {
            // Use sendBeacon if available for teardown resilience
            if (typeof navigator.sendBeacon === 'function') {
                navigator.sendBeacon(this.endpoint, JSON.stringify(payload));
            } else {
                await fetch(this.endpoint, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
            }
        } catch (e) {
            // Restore failed batch to buffer
            this.buffer = [...payload.events, ...this.buffer];
            // Enforce max buffer size
            if (this.buffer.length > 500) this.buffer = this.buffer.slice(-500);
        }
    }
}
