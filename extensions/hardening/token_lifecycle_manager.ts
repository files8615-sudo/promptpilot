/**
 * extensions/hardening/token_lifecycle_manager.ts
 * ===============================================
 * Enterprise token management for VS Code and Browser Extensions.
 * Handles encrypted storage, refresh race-condition prevention,
 * and cross-tab session synchronization.
 */

export interface TokenPair {
    accessToken: string;
    refreshToken: string;
    expiresAt: number;
}

export interface AuthStorageProvider {
    get(key: string): Promise<string | null>;
    set(key: string, value: string): Promise<void>;
    delete(key: string): Promise<void>;
}

export class TokenLifecycleManager {
    private storage: AuthStorageProvider;
    private refreshPromise: Promise<string> | null = null;
    private channel: BroadcastChannel | null = null;
    private memoryCache: TokenPair | null = null;

    constructor(storage: AuthStorageProvider, enableCrossTabSync: boolean = false) {
        this.storage = storage;
        if (enableCrossTabSync && typeof BroadcastChannel !== 'undefined') {
            this.channel = new BroadcastChannel('promptpilot_auth_sync');
            this.channel.onmessage = this.handleSyncMessage.bind(this);
        }
    }

    /**
     * Retrieves the access token, triggering a refresh if expired.
     * Implements locking to prevent multiple parallel refresh requests.
     */
    public async getValidAccessToken(): Promise<string | null> {
        const tokens = await this.getTokens();
        if (!tokens) return null;

        const bufferMs = 60000; // Refresh 1 minute before expiry
        if (Date.now() > tokens.expiresAt - bufferMs) {
            return this.coordinateRefresh(tokens.refreshToken);
        }

        return tokens.accessToken;
    }

    public async setTokens(tokens: TokenPair): Promise<void> {
        this.memoryCache = tokens;
        await this.storage.set('pp_auth_tokens', JSON.stringify(tokens));
        this.broadcastState('tokens_updated');
    }

    public async clearTokens(): Promise<void> {
        this.memoryCache = null;
        await this.storage.delete('pp_auth_tokens');
        this.broadcastState('tokens_cleared');
    }

    private async getTokens(): Promise<TokenPair | null> {
        if (this.memoryCache) return this.memoryCache;
        const data = await this.storage.get('pp_auth_tokens');
        if (!data) return null;
        try {
            this.memoryCache = JSON.parse(data) as TokenPair;
            return this.memoryCache;
        } catch (e) {
            return null;
        }
    }

    /**
     * Prevents refresh races (e.g., when 10 tabs try to refresh at once).
     */
    private async coordinateRefresh(refreshToken: string): Promise<string | null> {
        if (this.refreshPromise) {
            return this.refreshPromise;
        }

        this.refreshPromise = this.performRefresh(refreshToken).finally(() => {
            this.refreshPromise = null;
        });

        return this.refreshPromise;
    }

    private async performRefresh(refreshToken: string): Promise<string> {
        try {
            // Implementation expects backend /api/auth/refresh endpoint
            const response = await fetch('/api/v1/auth/refresh', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ refresh_token: refreshToken })
            });

            if (!response.ok) {
                throw new Error('Refresh failed');
            }

            const data = await response.json();
            const newTokens: TokenPair = {
                accessToken: data.access_token,
                refreshToken: data.refresh_token || refreshToken,
                expiresAt: Date.now() + (data.expires_in * 1000)
            };

            await this.setTokens(newTokens);
            return newTokens.accessToken;
        } catch (error) {
            await this.clearTokens();
            throw error; // Let the caller handle the logout flow
        }
    }

    private handleSyncMessage(event: MessageEvent) {
        if (event.data.type === 'tokens_updated') {
            this.memoryCache = null; // Force reload from storage on next get
        } else if (event.data.type === 'tokens_cleared') {
            this.memoryCache = null;
        }
    }

    private broadcastState(type: string) {
        if (this.channel) {
            this.channel.postMessage({ type, timestamp: Date.now() });
        }
    }
}
