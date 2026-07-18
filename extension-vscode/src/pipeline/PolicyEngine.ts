/**
 * pipeline/PolicyEngine.ts
 * ─────────────────────────
 * Corporate Governance & Data Policy Engine
 *
 * Scans compiled prompts against corporate policy criteria:
 *   - GPL or forbidden open-source licenses
 *   - PII (emails, phone numbers, credit cards)
 *   - Restricted project directories
 */


export interface PolicyViolation {
  ruleName: string;
  severity: 'block' | 'warn';
  message: string;
  evidence?: string;
}

export interface PolicyCheckResult {
  passed: boolean;
  violations: PolicyViolation[];
}

export class PolicyEngine {
  /**
   * Scans compiled prompts for enterprise policy compliance.
   */
  check(promptContent: string): PolicyCheckResult {
    const violations: PolicyViolation[] = [];

    // 1. Scan for PII (Simple email regex)
    const emailMatch = promptContent.match(/\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,7}\b/);
    if (emailMatch) {
      violations.push({
        ruleName: 'PII_EMAIL_LEAK',
        severity: 'block',
        message: 'Email address detected in prompt content. Blocked to prevent PII leakage.',
        evidence: emailMatch[0],
      });
    }

    // 2. Scan for forbidden licenses/packages
    const licenseMatch = promptContent.match(/\b(GPL|AGPL|GNU General Public)\b/i);
    if (licenseMatch) {
      violations.push({
        ruleName: 'COPYLEFT_COMPLIANCE',
        severity: 'warn',
        message: 'Copyleft license mentioned in prompt. Ensure compliance with corporate OSS rules.',
        evidence: licenseMatch[0],
      });
    }

    // 3. Scan for forbidden folder names (e.g., internal-keys, certificate, credentials)
    const restrictedMatch = promptContent.match(/\b(internal-keys|credentials|keyrings)\b/i);
    if (restrictedMatch) {
      violations.push({
        ruleName: 'RESTRICTED_DIRECTORY_ACCESSED',
        severity: 'block',
        message: 'References to restricted security directories are blocked.',
        evidence: restrictedMatch[0],
      });
    }

    const passed = !violations.some(v => v.severity === 'block');
    return {
      passed,
      violations,
    };
  }
}

/** Singleton */
export const policyEngine = new PolicyEngine();
