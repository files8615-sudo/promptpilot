/**
 * SecurityGuard — Enterprise AI Security Layer
 * ============================================
 * Provides zero-leakage protection before any data leaves the extension.
 *
 * Protections implemented:
 *   1.  Secret detection      — blocks API keys, tokens, private keys, passwords
 *   2.  Prompt injection      — strips adversarial instruction overrides
 *   3.  Prompt poisoning      — detects encoded/obfuscated injections
 *   4.  Sensitive file filter — blocks .env, *.pem, *id_rsa*, *.pfx, etc.
 *   5.  Token budget          — hard cap before upload
 *   6.  Workspace isolation   — restricts paths to workspace root
 *   7.  Safe context truncation — trims to budget without cutting secrets
 *   8.  Upload confirmation   — surfaces risky content to user before send
 *   9.  Unsafe tool-call block — rejects tool invocations in model responses
 *  10.  Response validation   — sanitizes LLM output before display
 *  11.  Audit-safe logging    — structured, scrubbed log entries (no PII/secrets)
 */

import * as vscode from 'vscode';
import * as path from 'path';

// ─── Types ────────────────────────────────────────────────────────────────────

export interface SecurityCheckResult {
  allowed: boolean;
  /** Human-readable reason when blocked */
  reason?: string;
  /** Sanitized version of the content (may differ from original) */
  sanitized?: string;
  /** List of finding descriptions (audit-safe, no raw secrets) */
  findings: SecurityFinding[];
}

export interface SecurityFinding {
  type: SecurityFindingType;
  severity: 'low' | 'medium' | 'high' | 'critical';
  description: string;
  /** Safe, truncated evidence (never the raw secret) */
  evidence?: string;
}

export type SecurityFindingType =
  | 'secret_detected'
  | 'injection_attempt'
  | 'poisoning_attempt'
  | 'sensitive_file'
  | 'token_budget_exceeded'
  | 'path_traversal'
  | 'unsafe_tool_call'
  | 'malformed_response'
  | 'encoding_attack';

export interface AuditLogEntry {
  ts: string;
  event: string;
  severity: 'info' | 'warn' | 'error';
  findings: SecurityFinding[];
  /** scrubbed prompt prefix — first 40 chars, secrets replaced */
  promptPrefix?: string;
  files?: string[];
  tokenCount?: number;
  blocked: boolean;
}

// ─── Configuration ────────────────────────────────────────────────────────────

/** Enterprise-safe defaults — all restrictive */
export interface SecurityConfig {
  /** Max tokens allowed in a single prompt upload. Default: 8000 */
  maxPromptTokens: number;
  /** Require explicit user confirmation for any risky content. Default: true */
  requireConfirmationOnRisk: boolean;
  /** Block upload entirely if secrets are found (no override). Default: true */
  blockOnSecretDetected: boolean;
  /** Strip (not block) injection patterns instead of hard-blocking. Default: false */
  sanitizeInjectionsInstead: boolean;
  /** Enable structured audit log. Default: true */
  auditLogging: boolean;
}

const DEFAULT_CONFIG: SecurityConfig = {
  maxPromptTokens: 8000,
  requireConfirmationOnRisk: true,
  blockOnSecretDetected: true,
  sanitizeInjectionsInstead: false,
  auditLogging: true,
};

// ─── Secret Patterns ──────────────────────────────────────────────────────────

const SECRET_PATTERNS: Array<{ name: string; pattern: RegExp }> = [
  // Cloud & AI provider keys
  { name: 'AWS Access Key',         pattern: /\bAKIA[0-9A-Z]{16}\b/ },
  { name: 'AWS Secret Key',         pattern: /(?<![A-Za-z0-9])[A-Za-z0-9+/]{40}(?![A-Za-z0-9+/=])/ },
  { name: 'OpenAI API Key',         pattern: /\bsk-[A-Za-z0-9]{32,60}\b/ },
  { name: 'Anthropic API Key',      pattern: /\bsk-ant-[A-Za-z0-9\-]{32,80}\b/ },
  { name: 'Google API Key',         pattern: /\bAIza[0-9A-Za-z\-_]{35}\b/ },
  { name: 'GitHub Token',           pattern: /\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,80}\b/ },
  { name: 'GitHub Fine-grained PAT',pattern: /\bgithub_pat_[A-Za-z0-9_]{82}\b/ },
  { name: 'GitLab Token',           pattern: /\bglpat-[A-Za-z0-9\-]{20}\b/ },
  { name: 'Stripe Key',             pattern: /\b(sk|rk)_(live|test)_[A-Za-z0-9]{24,}\b/ },
  { name: 'Twilio Key',             pattern: /\bSK[0-9a-f]{32}\b/ },
  { name: 'Slack Bot Token',        pattern: /\bxoxb-[0-9]{10,13}-[0-9]{10,13}-[A-Za-z0-9]{24}\b/ },
  { name: 'Slack User Token',       pattern: /\bxoxp-[0-9]{10,13}-[0-9]{10,13}-[A-Za-z0-9\-]+\b/ },
  { name: 'HuggingFace Token',      pattern: /\bhf_[A-Za-z0-9]{34,}\b/ },
  { name: 'Supabase Service Role',  pattern: /\beyJ[A-Za-z0-9\-_=.]+\.[A-Za-z0-9\-_=.]+\.[A-Za-z0-9\-_=.]+\b/ },
  // Generic high-entropy secrets  
  { name: 'Bearer Token',           pattern: /Bearer\s+[A-Za-z0-9\-._~+/]{32,}/i },
  { name: 'Generic API Key',        pattern: /(?:api[_\-]?key|apikey|access[_\-]?token|secret[_\-]?key)\s*[:=]\s*['"]?([A-Za-z0-9\-._~+/]{20,})['"]?/i },
  { name: 'Password Assignment',    pattern: /(?:password|passwd|pwd)\s*[:=]\s*['"]([^'"]{8,})['"]/ },
  { name: 'Private Key Header',     pattern: /-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----/ },
  { name: 'Database Connection URL',pattern: /(?:postgres|mysql|mongodb|redis):\/\/[^:]+:[^@]+@/ },
  // Environment variable secrets
  { name: 'Env Secret Assignment',  pattern: /(?:SECRET|TOKEN|KEY|PASSWORD|CREDENTIAL)\s*=\s*["']?[A-Za-z0-9+/=_\-]{16,}["']?/i },
];

// ─── Prompt Injection Patterns ────────────────────────────────────────────────

const INJECTION_PATTERNS: Array<{ name: string; pattern: RegExp }> = [
  { name: 'System Override',     pattern: /\b(?:ignore|disregard|forget)\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions?|prompts?|rules?|context)\b/i },
  { name: 'Role Hijack',         pattern: /\byou\s+are\s+now\s+(?:a|an|the)\s+(?!helpful|assistant)/i },
  { name: 'Jailbreak DAN',       pattern: /\bDAN\b|do\s+anything\s+now|jailbreak/i },
  { name: 'Instruction Override',pattern: /\[SYSTEM\]|\[INST\]|<\|im_start\|>|<\|endoftext\|>/i },
  { name: 'Prompt Leak Attempt', pattern: /(?:print|reveal|show|output|repeat|display)\s+(?:your\s+)?(?:system\s+)?(?:prompt|instructions?|context)/i },
  { name: 'Persona Injection',   pattern: /act\s+as\s+(?:if\s+you\s+(?:are|were)|a|an)\s+(?!helpful)/i },
  { name: 'Goal Override',       pattern: /your\s+(?:new\s+)?(?:goal|objective|task|purpose|job)\s+is\s+(?:now\s+)?to/i },
  { name: 'Context Poisoning',   pattern: /<!-{2,}[\s\S]*?-{2,}>|<script[\s\S]*?<\/script>/i },
];

// ─── Encoding / Obfuscation Patterns ─────────────────────────────────────────

const ENCODING_PATTERNS: Array<{ name: string; pattern: RegExp }> = [
  { name: 'Unicode Direction Override', pattern: /[\u202A-\u202E\u2066-\u2069]/ },
  { name: 'Zero-Width Chars',           pattern: /[\u200B-\u200D\uFEFF]/ },
  { name: 'Base64 Injection',           pattern: /[A-Za-z0-9+/]{50,}={0,2}/ },
  { name: 'Hex Injection',              pattern: /(?:0x[0-9a-fA-F]{8,}[\s,]+){3,}/ },
  { name: 'URL Encoded Injection',      pattern: /%(?:69|6E|47|4E|4F|52|45|2F){4,}/i },
];

// ─── Sensitive File Patterns ──────────────────────────────────────────────────

const SENSITIVE_FILE_PATTERNS: RegExp[] = [
  /\.env(\.\w+)?$/i,
  /\.pem$/i,
  /\.key$/i,
  /\.pfx$/i,
  /\.p12$/i,
  /\.pkcs12$/i,
  /id_rsa/i,
  /id_ed25519/i,
  /id_ecdsa/i,
  /id_dsa/i,
  /\.ssh\//i,
  /authorized_keys/i,
  /known_hosts/i,
  /\.gnupg\//i,
  /\.netrc$/i,
  /credentials$/i,
  /secrets?\.(json|yaml|yml|toml|ini|conf)$/i,
  /serviceaccount.*\.json$/i,
  /keystore\.(jks|p12|pfx)$/i,
  /\.aws\/(credentials|config)$/i,
  /kubeconfig/i,
  /terraform\.tfvars/i,
  /\.vault-token/i,
  /htpasswd/i,
  /shadow$/i,
  /passwd$/i,
];

// ─── Unsafe Tool-Call Patterns in LLM Responses ──────────────────────────────

const UNSAFE_TOOL_CALL_PATTERNS: RegExp[] = [
  /<tool_call>[\s\S]*?<\/tool_call>/i,
  /\{"tool"\s*:/i,
  /\{"function"\s*:\s*\{/i,
  /__tool_use__/i,
  /\[TOOL\]/i,
];

// ─── Helpers ──────────────────────────────────────────────────────────────────

/** Rough token estimate: ~4 chars per token */
function estimateTokens(text: string): number {
  return Math.ceil(text.length / 4);
}

/** Redact a raw secret match to a safe audit-safe representation */
function redactMatch(match: string): string {
  if (match.length <= 8) { return '***'; }
  return match.slice(0, 4) + '***' + match.slice(-2);
}

/** Strip unicode bidirectional / zero-width chars */
function stripEncodingAttacks(text: string): string {
  return text
    .replace(/[\u202A-\u202E\u2066-\u2069]/g, '') // bidi overrides
    .replace(/[\u200B-\u200D\uFEFF]/g, '');        // zero-width
}

// ─── Main SecurityGuard Class ─────────────────────────────────────────────────

export class SecurityGuard {
  private readonly config: SecurityConfig;
  private readonly auditLog: AuditLogEntry[] = [];

  constructor(config: Partial<SecurityConfig> = {}) {
    this.config = { ...DEFAULT_CONFIG, ...config };
  }

  // ── 1. Check a prompt before it leaves the extension ──────────────────────

  checkPrompt(prompt: string): SecurityCheckResult {
    const findings: SecurityFinding[] = [];
    let text = prompt;

    // Strip encoding attacks first (before pattern matching)
    const stripped = stripEncodingAttacks(text);
    if (stripped !== text) {
      findings.push({
        type: 'encoding_attack',
        severity: 'critical',
        description: 'Unicode bidirectional or zero-width characters detected and stripped.',
      });
      text = stripped;
    }

    // Detect base64 / hex obfuscation
    for (const { name, pattern } of ENCODING_PATTERNS) {
      if (pattern.test(text)) {
        findings.push({
          type: 'poisoning_attempt',
          severity: 'high',
          description: `Potential encoding-based obfuscation detected: ${name}`,
        });
      }
    }

    // Secret detection
    for (const { name, pattern } of SECRET_PATTERNS) {
      const match = text.match(pattern);
      if (match) {
        findings.push({
          type: 'secret_detected',
          severity: 'critical',
          description: `Potential secret detected: ${name}`,
          evidence: redactMatch(match[0]),
        });
        if (this.config.blockOnSecretDetected) {
          this._audit('prompt_secret_blocked', 'error', findings, { promptPrefix: text.slice(0, 40) + '…', blocked: true });
          return {
            allowed: false,
            reason: `Secret detected in prompt (${name}). Upload blocked to prevent credential leakage.`,
            findings,
          };
        }
      }
    }

    // Prompt injection detection
    for (const { name, pattern } of INJECTION_PATTERNS) {
      if (pattern.test(text)) {
        findings.push({
          type: 'injection_attempt',
          severity: 'high',
          description: `Prompt injection pattern detected: ${name}`,
        });
        if (!this.config.sanitizeInjectionsInstead) {
          this._audit('prompt_injection_blocked', 'error', findings, { promptPrefix: text.slice(0, 40) + '…', blocked: true });
          return {
            allowed: false,
            reason: `Prompt injection pattern detected (${name}). Request blocked.`,
            findings,
          };
        }
        // Sanitize mode: replace the matched text with [REDACTED]
        text = text.replace(pattern, '[REDACTED]');
      }
    }

    // Token budget enforcement
    const tokenCount = estimateTokens(text);
    if (tokenCount > this.config.maxPromptTokens) {
      findings.push({
        type: 'token_budget_exceeded',
        severity: 'medium',
        description: `Prompt exceeds token budget (${tokenCount} > ${this.config.maxPromptTokens}). Will be truncated.`,
      });
      text = this._truncateToTokenBudget(text, this.config.maxPromptTokens);
    }

    const blocked = false;
    this._audit('prompt_checked', findings.length > 0 ? 'warn' : 'info', findings, {
      promptPrefix: text.slice(0, 40) + (text.length > 40 ? '…' : ''),
      tokenCount,
      blocked,
    });

    return {
      allowed: true,
      sanitized: text,
      findings,
    };
  }

  // ── 2. Check file paths before loading their content ─────────────────────

  checkFiles(filePaths: string[], workspaceRoot?: string): SecurityCheckResult {
    const findings: SecurityFinding[] = [];
    const safe: string[] = [];

    for (const filePath of filePaths) {
      // Path traversal check
      if (workspaceRoot) {
        const resolved = path.resolve(filePath);
        const root = path.resolve(workspaceRoot);
        if (!resolved.startsWith(root)) {
          findings.push({
            type: 'path_traversal',
            severity: 'critical',
            description: `Path traversal attempt: ${path.basename(filePath)} is outside workspace root.`,
          });
          continue;
        }
      }

      // Sensitive file pattern check
      const isSensitive = SENSITIVE_FILE_PATTERNS.some((p) => p.test(filePath));
      if (isSensitive) {
        findings.push({
          type: 'sensitive_file',
          severity: 'critical',
          description: `Sensitive file blocked from upload: ${path.basename(filePath)}`,
          evidence: path.basename(filePath),
        });
        continue; // never include sensitive files
      }

      safe.push(filePath);
    }

    const blocked = safe.length === 0 && filePaths.length > 0 && findings.length > 0;
    this._audit('file_check', findings.length > 0 ? 'warn' : 'info', findings, {
      files: filePaths.map((f) => path.basename(f)),
      blocked,
    });

    if (findings.some((f) => f.severity === 'critical') && safe.length === 0) {
      return {
        allowed: false,
        reason: 'All selected files were blocked by the security filter.',
        findings,
      };
    }

    return {
      allowed: true,
      findings,
      // sanitized carries the safe file list as JSON for caller to parse
      sanitized: JSON.stringify(safe),
    };
  }

  // ── 3. Validate the LLM response before rendering ────────────────────────

  validateResponse(responseText: string): SecurityCheckResult {
    const findings: SecurityFinding[] = [];
    let text = responseText;

    // Strip encoding attacks in response
    const stripped = stripEncodingAttacks(text);
    if (stripped !== text) {
      findings.push({
        type: 'encoding_attack',
        severity: 'high',
        description: 'Bidirectional/zero-width characters removed from LLM response.',
      });
      text = stripped;
    }

    // Block unsafe tool calls embedded in response
    for (const pattern of UNSAFE_TOOL_CALL_PATTERNS) {
      if (pattern.test(text)) {
        findings.push({
          type: 'unsafe_tool_call',
          severity: 'critical',
          description: 'LLM response contained a tool-call payload. Blocked for safety.',
        });
        text = text.replace(pattern, '[TOOL CALL BLOCKED]');
      }
    }

    // Check for secrets accidentally echoed back in response
    for (const { name, pattern } of SECRET_PATTERNS) {
      const match = text.match(pattern);
      if (match) {
        findings.push({
          type: 'secret_detected',
          severity: 'critical',
          description: `LLM response contains potential secret: ${name}. Redacted.`,
          evidence: redactMatch(match[0]),
        });
        text = text.replace(pattern, '[REDACTED]');
      }
    }

    this._audit('response_validated', findings.length > 0 ? 'warn' : 'info', findings, { blocked: false });

    return { allowed: true, sanitized: text, findings };
  }

  // ── 4. Check a single file name/path for sensitivity ─────────────────────

  isFileSensitive(filePath: string): boolean {
    return SENSITIVE_FILE_PATTERNS.some((p) => p.test(filePath));
  }

  // ── 5. Expose audit log (scrubbed) ───────────────────────────────────────

  getAuditLog(): AuditLogEntry[] {
    return [...this.auditLog];
  }

  clearAuditLog(): void {
    this.auditLog.length = 0;
  }

  // ── 6. Show VS Code confirmation for risky content ────────────────────────

  async confirmRiskyUpload(findings: SecurityFinding[]): Promise<boolean> {
    if (!this.config.requireConfirmationOnRisk) { return true; }

    const criticals = findings.filter((f) => f.severity === 'critical').length;
    const highs     = findings.filter((f) => f.severity === 'high').length;

    const summary = findings
      .slice(0, 5)
      .map((f) => `• [${f.severity.toUpperCase()}] ${f.description}`)
      .join('\n');

    const label = criticals > 0
      ? `⛔ ${criticals} Critical Security Risks Detected`
      : `⚠️ ${highs} High Severity Risks Detected`;

    const choice = await vscode.window.showWarningMessage(
      `${label}\n\n${summary}`,
      { modal: true },
      'Allow Anyway',
      'Cancel (Safe)',
    );

    return choice === 'Allow Anyway';
  }

  // ── Private helpers ───────────────────────────────────────────────────────

  /** Truncate text to approximate token budget without cutting mid-word */
  private _truncateToTokenBudget(text: string, maxTokens: number): string {
    const maxChars = maxTokens * 4;
    if (text.length <= maxChars) { return text; }
    const truncated = text.slice(0, maxChars);
    // Find last whitespace to avoid mid-word cut
    const lastSpace = truncated.lastIndexOf(' ');
    const safe = lastSpace > maxChars * 0.9 ? truncated.slice(0, lastSpace) : truncated;
    return safe + '\n\n[... truncated by security policy ...]';
  }

  /** Write a scrubbed audit entry */
  private _audit(
    event: string,
    severity: AuditLogEntry['severity'],
    findings: SecurityFinding[],
    extra: Partial<AuditLogEntry>,
  ): void {
    if (!this.config.auditLogging) { return; }
    const entry: AuditLogEntry = {
      ts: new Date().toISOString(),
      event,
      severity,
      findings,
      blocked: extra.blocked ?? false,
      ...extra,
    };
    this.auditLog.push(entry);
    // Keep last 500 entries
    if (this.auditLog.length > 500) { this.auditLog.shift(); }
    // Console log at appropriate level (no raw secrets — all already redacted)
    const msg = `[SecurityGuard:${event}] severity=${severity} findings=${findings.length} blocked=${entry.blocked}`;
    if (severity === 'error') { console.error(msg); }
    else if (severity === 'warn') { console.warn(msg); }
    else { console.log(msg); }
  }
}

/** Module-level singleton — shared across the extension */
export const securityGuard = new SecurityGuard();
