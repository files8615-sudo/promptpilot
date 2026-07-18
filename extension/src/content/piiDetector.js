/**
 * PromptPilot — PII & Sensitive Data Detector
 * Runs entirely in the content script. Zero network calls.
 * Returns structured findings with type, masked snippet, and severity.
 */

// ── Pattern Definitions ───────────────────────────────────────────────────────

const PATTERNS = [
  {
    type: "password",
    label: "Password",
    severity: "critical",
    emoji: "🔐",
    regex: /\b(?:password|passwd|pwd|secret)\s*[:=]\s*\S{4,}/gi,
    mask: (m) => m.replace(/[:=]\s*\S+/, ": [REDACTED]"),
  },
  {
    type: "api_key_openai",
    label: "OpenAI API Key",
    severity: "critical",
    emoji: "🔑",
    regex: /\bsk-(?:proj-)?[A-Za-z0-9_\-]{20,}\b/g,
    mask: (m) => m.slice(0, 7) + "..." + m.slice(-4),
  },
  {
    type: "api_key_anthropic",
    label: "Anthropic API Key",
    severity: "critical",
    emoji: "🔑",
    regex: /\bsk-ant-[A-Za-z0-9_\-]{20,}\b/g,
    mask: (m) => m.slice(0, 10) + "..." + m.slice(-4),
  },
  {
    type: "api_key_github",
    label: "GitHub Token",
    severity: "critical",
    emoji: "🔑",
    regex: /\bgh[pousr]_[A-Za-z0-9]{36,}\b/g,
    mask: (m) => m.slice(0, 6) + "..." + m.slice(-4),
  },
  {
    type: "api_key_generic",
    label: "API Key",
    severity: "high",
    emoji: "🔑",
    regex: /\b(?:api[_-]?key|apikey|access[_-]?token|auth[_-]?token)\s*[:=]\s*["']?[A-Za-z0-9_\-]{16,}["']?/gi,
    mask: (m) => m.replace(/[:=]\s*["']?[A-Za-z0-9_\-]+["']?/, ": [REDACTED]"),
  },
  {
    type: "aws_access_key",
    label: "AWS Access Key",
    severity: "critical",
    emoji: "☁️",
    regex: /\bAKIA[0-9A-Z]{16}\b/g,
    mask: (m) => m.slice(0, 8) + "..." + m.slice(-4),
  },
  {
    type: "aws_secret_key",
    label: "AWS Secret Key",
    severity: "critical",
    emoji: "☁️",
    regex: /\b(?:aws[_-]?secret|secret[_-]?access[_-]?key)\s*[:=]\s*["']?[A-Za-z0-9+/]{40}["']?/gi,
    mask: (m) => m.replace(/[:=]\s*["']?[A-Za-z0-9+/]+["']?/, ": [REDACTED]"),
  },
  {
    type: "jwt",
    label: "JWT Token",
    severity: "high",
    emoji: "🎟️",
    regex: /\beyJ[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\b/g,
    mask: (m) => m.slice(0, 12) + "..." + m.slice(-6),
  },
  {
    type: "private_key",
    label: "Private Key",
    severity: "critical",
    emoji: "🗝️",
    regex: /-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----/g,
    mask: () => "-----BEGIN PRIVATE KEY [REDACTED]-----",
  },
  {
    type: "email",
    label: "Email Address",
    severity: "medium",
    emoji: "📧",
    regex: /\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b/g,
    mask: (m) => {
      const [user, domain] = m.split("@");
      return user.slice(0, 2) + "***@" + domain;
    },
  },
  {
    type: "phone",
    label: "Phone Number",
    severity: "medium",
    emoji: "📱",
    regex: /\b(?:\+?1[-.\s]?)?\(?[0-9]{3}\)?[-.\s]?[0-9]{3}[-.\s]?[0-9]{4}\b/g,
    mask: (m) => m.slice(0, 3) + "***" + m.slice(-2),
  },
  {
    type: "credit_card",
    label: "Credit Card Number",
    severity: "critical",
    emoji: "💳",
    regex: /\b(?:4[0-9]{12}(?:[0-9]{3})?|5[1-5][0-9]{14}|3[47][0-9]{13}|6(?:011|5[0-9]{2})[0-9]{12})\b/g,
    mask: (m) => "****-****-****-" + m.slice(-4),
  },
  {
    type: "ssn",
    label: "Social Security Number",
    severity: "critical",
    emoji: "🪪",
    regex: /\b(?!000|666|9\d{2})\d{3}[-\s]?(?!00)\d{2}[-\s]?(?!0000)\d{4}\b/g,
    mask: () => "***-**-****",
  },
  {
    type: "pii_name_context",
    label: "PII Context",
    severity: "low",
    emoji: "👤",
    regex: /\b(?:my name is|i am|i'm|i'm called)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+/g,
    mask: (m) => m.replace(/[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+/, "[NAME]"),
  },
  {
    type: "secret_env",
    label: "Secret / Environment Variable",
    severity: "high",
    emoji: "🔒",
    regex: /\b(?:SECRET|TOKEN|PRIVATE|CREDENTIAL)[S]?\s*[:=]\s*["']?\w{8,}["']?/g,
    mask: (m) => m.replace(/[:=]\s*["']?\w+["']?/, ": [REDACTED]"),
  },
];

// ── Main Export ───────────────────────────────────────────────────────────────

/**
 * Scan text for sensitive data.
 * @param {string} text
 * @returns {{ hasSensitive: boolean, findings: Finding[], criticalCount: number }}
 */
export function detectSensitiveData(text) {
  if (!text || typeof text !== "string") {
    return { hasSensitive: false, findings: [], criticalCount: 0 };
  }

  const findings = [];
  const seen = new Set();

  for (const pattern of PATTERNS) {
    // Reset regex state
    pattern.regex.lastIndex = 0;
    let match;
    while ((match = pattern.regex.exec(text)) !== null) {
      const raw = match[0];
      const key = `${pattern.type}:${raw.slice(0, 20)}`;
      if (seen.has(key)) continue;
      seen.add(key);

      const masked = pattern.mask ? pattern.mask(raw) : raw.slice(0, 6) + "...";
      findings.push({
        type: pattern.type,
        label: pattern.label,
        severity: pattern.severity,
        emoji: pattern.emoji,
        snippet: masked,
        start: match.index,
        end: match.index + raw.length,
      });
    }
  }

  // Sort by severity: critical > high > medium > low
  const severityOrder = { critical: 0, high: 1, medium: 2, low: 3 };
  findings.sort((a, b) => severityOrder[a.severity] - severityOrder[b.severity]);

  const criticalCount = findings.filter((f) => f.severity === "critical").length;
  const highCount = findings.filter((f) => f.severity === "high").length;

  return {
    hasSensitive: findings.length > 0,
    findings,
    criticalCount,
    highCount,
    summary: buildSummary(findings),
  };
}

function buildSummary(findings) {
  if (findings.length === 0) return null;
  const labels = [...new Set(findings.map((f) => f.label))];
  if (labels.length === 1) return `${labels[0]} detected`;
  if (labels.length === 2) return `${labels[0]} and ${labels[1]} detected`;
  return `${labels[0]}, ${labels[1]}, and ${labels.length - 2} more sensitive items detected`;
}

/**
 * Check if a domain is in the always-allow list (stored in chrome.storage.local)
 */
export async function isDomainAllowed(hostname) {
  try {
    const result = await chrome.storage.local.get(["pp_pii_allowed_domains"]);
    const list = Array.isArray(result?.pp_pii_allowed_domains) ? result.pp_pii_allowed_domains : [];
    return list.includes(hostname);
  } catch {
    return false;
  }
}

/**
 * Add a domain to the always-allow list
 */
export async function allowDomain(hostname) {
  try {
    const result = await chrome.storage.local.get(["pp_pii_allowed_domains"]);
    const list = Array.isArray(result?.pp_pii_allowed_domains) ? result.pp_pii_allowed_domains : [];
    if (!list.includes(hostname)) {
      await chrome.storage.local.set({ pp_pii_allowed_domains: [...list, hostname] });
    }
  } catch {
    // ignore
  }
}

/**
 * Remove a domain from the always-allow list
 */
export async function removeDomainAllowance(hostname) {
  try {
    const result = await chrome.storage.local.get(["pp_pii_allowed_domains"]);
    const list = Array.isArray(result?.pp_pii_allowed_domains) ? result.pp_pii_allowed_domains : [];
    await chrome.storage.local.set({
      pp_pii_allowed_domains: list.filter((d) => d !== hostname),
    });
  } catch {
    // ignore
  }
}
