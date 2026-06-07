import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jwtRefreshService } from '../../src/jwtRefreshService';

function resetService(): void {
  jwtRefreshService.stop();
  jwtRefreshService.setSession(null);
  vi.restoreAllMocks();
}

describe('jwtRefreshService', () => {
  beforeEach(() => {
    resetService();
  });

  it('refreshes expiring tokens and returns the new access token', async () => {
    const reAuth = vi.fn();
    jwtRefreshService.start(
      {
        auth: {
          refreshSession: async () => ({
            data: {
              session: {
                access_token: 'new-token',
                refresh_token: 'refresh-token',
                expires_at: Math.floor(Date.now() / 1000) + 3600,
                user: { id: 'user-1', email: 'user@example.com' },
              },
            },
            error: null,
          }),
        },
      },
      reAuth
    );

    jwtRefreshService.setSession({
      access_token: 'old-token',
      refresh_token: 'refresh-token',
      expires_at: Math.floor(Date.now() / 1000) + 10,
      user: { id: 'user-1' },
    });

    await expect(jwtRefreshService.getValidToken()).resolves.toBe('new-token');
    expect(reAuth).not.toHaveBeenCalled();
  });

  it('prompts for re-auth when refresh fails', async () => {
    const reAuth = vi.fn();
    jwtRefreshService.start(
      {
        auth: {
          refreshSession: async () => ({
            data: null,
            error: new Error('refresh failed'),
          }),
        },
      },
      reAuth
    );

    jwtRefreshService.setSession({
      access_token: 'old-token',
      refresh_token: 'refresh-token',
      expires_at: Math.floor(Date.now() / 1000) + 10,
      user: { id: 'user-1' },
    });

    await expect(jwtRefreshService.handleUnauthorized()).resolves.toBeUndefined();
    expect(reAuth).toHaveBeenCalledTimes(1);
  });
});
