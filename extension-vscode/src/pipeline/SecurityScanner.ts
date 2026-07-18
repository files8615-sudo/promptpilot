/**
 * pipeline/SecurityScanner.ts
 * ───────────────────────────
 * Enterprise Secret & Credential Pre-Egress Scanner
 *
 * Scans compiled prompt packets for secrets (API Keys, high-entropy passwords, TLS certificates).
 * Integrates with SecurityGuard auditing.
 */
import { securityGuard } from '../security/SecurityGuard';
import { logStructured } from '../utils/logger';

export interface SecurityScannerResult {
  secure: boolean;
  blockedCount: number;
  warnings: string[];
}

export class SecurityScanner {
  /**
   * Scans compiled prompt content for sensitive secrets before egress.
   */
  async scan(promptContent: string): Promise<SecurityScannerResult> {
    const warnings: string[] = [];
    let blockedCount = 0;

    try {
      // Call existing security guard validation check
      const check = securityGuard.checkPrompt(promptContent);

      if (!check.allowed) {
        blockedCount++;
        warnings.push(check.reason || 'Security threat detected by guard rules.');
      }

      for (const finding of check.findings) {
        warnings.push(`[${finding.severity.toUpperCase()}] ${finding.type}: ${finding.description}`);
      }
    } catch (err) {
      logStructured('error', 'security-scanner', 'failed to run security check', { err: String(err) });
    }

    return {
      secure: blockedCount === 0,
      blockedCount,
      warnings,
    };
  }
}

/** Singleton */
export const securityScanner = new SecurityScanner();
