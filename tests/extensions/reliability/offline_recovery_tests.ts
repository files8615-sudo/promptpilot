/**
 * tests/extensions/reliability/offline_recovery_tests.ts
 * ======================================================
 * Validates offline resilience, request deduplication, and auth race prevention.
 * Uses Jest/Mocha syntax.
 */

import { ExtensionRecoveryEngine } from '../../../extensions/hardening/extension_recovery_engine';
import { TokenLifecycleManager } from '../../../extensions/hardening/token_lifecycle_manager';

// Mock dependencies
class MockStorage {
    private data = new Map<string, string>();
    async get(key: string) { return this.data.get(key) || null; }
    async set(key: string, value: string) { this.data.set(key, value); }
    async delete(key: string) { this.data.delete(key); }
}

describe('Extension Hardening: Offline Recovery', () => {
    let engine: ExtensionRecoveryEngine;
    let storage: MockStorage;

    beforeEach(() => {
        storage = new MockStorage();
        engine = new ExtensionRecoveryEngine({
            storageKey: 'test_queue',
            maxQueueSize: 50,
            storageProvider: storage
        });
        
        // Mock navigator.onLine
        Object.defineProperty(global, 'navigator', {
            value: { onLine: true },
            writable: true
        });
        
        // Mock fetch
        global.fetch = jest.fn(() => 
            Promise.resolve({ ok: true, json: () => Promise.resolve({ success: true }) })
        ) as jest.Mock;
    });

    test('queues requests when offline', async () => {
        // @ts-ignore
        global.navigator.onLine = false;

        const response = await engine.fetchWithRecovery('/api/test', 'POST', { data: 1 });
        
        expect(response.status).toBe('queued');
        expect(response.requestId).toBeDefined();

        const snapshot = await storage.get('test_queue');
        expect(snapshot).toContain('/api/test');
    });

    test('deduplicates queued requests using Idempotency-Key on reconnect', async () => {
        // @ts-ignore
        global.navigator.onLine = false;
        await engine.fetchWithRecovery('/api/test', 'POST', { data: 1 });
        
        // @ts-ignore
        global.navigator.onLine = true;
        
        const mockGetToken = jest.fn().mockResolvedValue('fake_token');
        await engine.processQueue(mockGetToken);

        expect(global.fetch).toHaveBeenCalledTimes(1);
        const fetchArgs = (global.fetch as jest.Mock).mock.calls[0];
        
        expect(fetchArgs[1].headers).toHaveProperty('Idempotency-Key');
        expect(fetchArgs[1].headers).toHaveProperty('Authorization', 'Bearer fake_token');
    });

    test('retains failed network requests in queue for retry', async () => {
        // @ts-ignore
        global.navigator.onLine = true;
        
        // Mock a network error
        global.fetch = jest.fn().mockRejectedValue(new TypeError('Failed to fetch'));

        const response = await engine.fetchWithRecovery('/api/test', 'POST', { data: 1 });
        expect(response.status).toBe('queued_for_retry');

        const snapshot = await storage.get('test_queue');
        expect(JSON.parse(snapshot as string).length).toBe(1);
    });
});

describe('Extension Hardening: Auth Race Prevention', () => {
    test('coordinateRefresh prevents multiple parallel refresh calls', async () => {
        const storage = new MockStorage();
        const manager = new TokenLifecycleManager(storage, false);
        
        // Mock the token to be expired
        await manager.setTokens({
            accessToken: 'old',
            refreshToken: 'refresh',
            expiresAt: Date.now() - 1000 // Expired
        });

        // Mock fetch for refresh endpoint with a delay to simulate race window
        let refreshCount = 0;
        global.fetch = jest.fn(async () => {
            refreshCount++;
            await new Promise(r => setTimeout(r, 50)); // simulate network delay
            return {
                ok: true,
                json: async () => ({ access_token: 'new', expires_in: 3600 })
            };
        }) as jest.Mock;

        // Trigger 5 parallel requests (like 5 panels opening in VS Code simultaneously)
        const results = await Promise.all([
            manager.getValidAccessToken(),
            manager.getValidAccessToken(),
            manager.getValidAccessToken(),
            manager.getValidAccessToken(),
            manager.getValidAccessToken(),
        ]);

        expect(results.every(t => t === 'new')).toBe(true);
        expect(refreshCount).toBe(1); // Only ONE network request should have been made!
    });
});
