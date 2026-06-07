export const IDENTITY_STATEMENT = "We are an intelligence layer across AI tools" as const;

export const IDENTITY_VALIDATION_CHECKLIST = [
  "Does the feature reinforce the platform as an intelligence layer across AI tools?",
  "Does the feature avoid claiming to be a standalone destination or replacement for the host tools?",
  "Does the feature preserve backend ownership of optimization, scoring, ROI, and cache decisions?",
  "Does the feature avoid duplicating logic in Browser, Web, or VS Code clients?",
  "Does the feature route all authoritative decisions through the backend brain?",
  "Does the feature reject local computation attempts instead of silently accepting them?",
] as const;

export const COPY_ENFORCEMENT_RULES = [
  "Use the identity statement or equivalent language in product copy when describing the platform.",
  "Do not describe client surfaces as independent decision engines.",
  "Do not claim local computation as a performance feature when the backend must own the decision.",
  "Do not soften identity violations with marketing language; block them.",
] as const;

export const PR_REVIEW_CHECKLIST = [
  "Confirm the change does not move prompt optimization, ROI, scoring, or cache logic into the client.",
  "Confirm the change uses backend-returned values only for authoritative decisions.",
  "Confirm the change preserves the global identity statement.",
  "Confirm the change includes a rejection path for client-side computation attempts.",
  "Confirm the change does not introduce duplicated business logic in a UI layer.",
] as const;

export interface IdentityValidationResult {
  valid: boolean;
  violations: string[];
}

const FORBIDDEN_IDENTITY_PATTERNS = [
  /standalone\s+tool/i,
  /replacement\s+for\s+.*AI/i,
  /compute\s+locally/i,
  /client-?side\s+decision/i,
  /duplicate\s+logic/i,
] as const;

export function validateFeatureIdentity(copy: string): IdentityValidationResult {
  const violations: string[] = [];
  const normalized = copy.trim();

  if (!normalized) {
    violations.push("Feature copy must not be empty.");
  }

  if (!normalized.toLowerCase().includes(IDENTITY_STATEMENT.toLowerCase())) {
    violations.push(`Feature copy must include the identity statement: ${IDENTITY_STATEMENT}.`);
  }

  for (const pattern of FORBIDDEN_IDENTITY_PATTERNS) {
    if (pattern.test(normalized)) {
      violations.push(`Forbidden identity pattern matched: ${pattern.source}`);
    }
  }

  return {
    valid: violations.length === 0,
    violations,
  };
}

export function enforceIdentityCopy(copy: string): void {
  const result = validateFeatureIdentity(copy);
  if (!result.valid) {
    throw new Error(result.violations.join(" "));
  }
}