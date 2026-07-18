/**
 * PromptPilot — Local Prompt Scorer
 * Pure heuristics, zero network calls, <5ms execution time.
 *
 * scorePrompt(text) → ScoreResult
 */

// ── Helpers ──────────────────────────────────────────────────────────────────

const ROLE_PATTERNS = [
  /\b(act as|you are|you're|pretend to be|role of|as a|as an)\b/i,
  /\b(expert|specialist|professional|senior|lead|principal)\b/i,
];

const CONSTRAINT_PATTERNS = [
  /\b(must|should|do not|don't|avoid|never|always|only|limit|restrict|ensure|make sure)\b/i,
  /\b(format|style|tone|length|words?|sentences?|paragraphs?|bullets?|list)\b/i,
];

const EXAMPLE_PATTERNS = [
  /\b(for example|e\.g\.|such as|like this|here'?s an example|example:|sample:)\b/i,
  /```[\s\S]+?```/,
];

const VAGUE_PATTERNS = [
  /\b(something|anything|stuff|things?|whatever|some|maybe|perhaps|kind of|sort of)\b/i,
  /\b(good|better|nice|great|cool|awesome|interesting|helpful)\b/i,
];

const IMPERATIVE_STARTERS = [
  /^(write|create|build|make|generate|design|develop|implement|explain|describe|analyze|summarize|list|provide|give|find|show|tell|compare|evaluate|review|fix|improve|optimize)/i,
];

const TECHNICAL_TERMS = [
  /\b(api|sdk|algorithm|function|class|method|variable|database|schema|endpoint|microservice|async|concurrent|distributed|latency|throughput)\b/i,
  /\b(hypothesis|regression|correlation|statistical|p-value|confidence interval|sample size)\b/i,
];

// PII regex (lightweight — full version in piiDetector.js)
const LIGHT_PII_PATTERNS = [
  /\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b/,         // email
  /\b(?:sk-|sk-proj-|AKIA|ghp_|ghs_|glpat-)[A-Za-z0-9_\-]{8,}\b/, // api keys
  /password\s*[:=]\s*\S+/i,                                          // password=xxx
  /\b4[0-9]{12}(?:[0-9]{3})?\b/,                                    // visa card
];

// Rough token estimate: ~4 chars per token
function estimateTokens(text) {
  return Math.ceil((text || "").length / 4);
}

function countSentences(text) {
  return (text.match(/[.!?]+\s/g) || []).length + 1;
}

function clamp(val, min = 0, max = 100) {
  return Math.max(min, Math.min(max, val));
}

// ── Dimension Scorers ─────────────────────────────────────────────────────────

function scoreQuality(text) {
  let score = 40; // baseline
  const reasons = [];
  const suggestions = [];

  const hasRole = ROLE_PATTERNS.some(p => p.test(text));
  const hasConstraint = CONSTRAINT_PATTERNS.some(p => p.test(text));
  const hasExample = EXAMPLE_PATTERNS.some(p => p.test(text));
  const hasImperative = IMPERATIVE_STARTERS.some(p => p.test(text.trim()));
  const isVague = VAGUE_PATTERNS.some(p => p.test(text));
  const len = text.trim().length;

  if (hasRole)        { score += 15; } else { reasons.push("No role/persona defined"); suggestions.push("Add 'Act as a [role]' to set context"); }
  if (hasConstraint)  { score += 15; } else { reasons.push("No constraints specified"); suggestions.push("Add constraints like format, length, or style requirements"); }
  if (hasExample)     { score += 12; } else { reasons.push("No examples provided"); suggestions.push("Include 1-2 examples to guide the output"); }
  if (hasImperative)  { score += 8;  }
  if (isVague)        { score -= 15; reasons.push("Contains vague language"); suggestions.push("Replace vague words with specific, concrete terms"); }
  if (len < 30)       { score -= 20; reasons.push("Prompt is too short"); suggestions.push("Provide more context and detail"); }
  else if (len < 80)  { score -= 8;  reasons.push("Prompt could be more detailed"); suggestions.push("Add background context or expected output format"); }
  else if (len > 800) { score += 8;  }

  return {
    score: clamp(score),
    reason: reasons[0] || "Prompt has good structural quality",
    suggestion: suggestions[0] || "Consider adding role context and output constraints",
  };
}

function scoreSecurity(text) {
  let score = 100;
  const findings = [];

  LIGHT_PII_PATTERNS.forEach((pattern, i) => {
    if (pattern.test(text)) {
      score -= 35;
      const types = ["email address", "API key", "password", "credit card number"];
      findings.push(types[i] || "sensitive data");
    }
  });

  if (/\b(ssn|social security|tax id|passport number)\b/i.test(text)) {
    score -= 40;
    findings.push("government ID");
  }

  return {
    score: clamp(score),
    reason: findings.length > 0
      ? `Contains ${findings.join(", ")} — potential data exposure`
      : "No sensitive data patterns detected",
    suggestion: findings.length > 0
      ? "Remove or redact sensitive information before submitting"
      : "Prompt appears safe to submit",
  };
}

function scoreCost(text) {
  const tokens = estimateTokens(text);
  let score = 100;
  const reasons = [];
  const suggestions = [];

  if (tokens > 2000)      { score -= 40; reasons.push(`Very long (≈${tokens} tokens)`); suggestions.push("Compress by removing redundant explanations"); }
  else if (tokens > 800)  { score -= 20; reasons.push(`Long prompt (≈${tokens} tokens)`); suggestions.push("Consider shortening repetitive sections"); }
  else if (tokens > 400)  { score -= 8;  reasons.push(`Moderate length (≈${tokens} tokens)`); }
  else if (tokens < 20)   { score -= 15; reasons.push("Very short — may need multiple iterations"); }

  // Repetition penalty
  const words = text.toLowerCase().split(/\s+/);
  const unique = new Set(words);
  const repetitionRatio = unique.size / words.length;
  if (repetitionRatio < 0.5 && words.length > 20) {
    score -= 15;
    reasons.push("High word repetition increases cost");
    suggestions.push("Remove redundant phrases to reduce token count");
  }

  return {
    score: clamp(score),
    reason: reasons[0] || `Efficient prompt (≈${tokens} tokens)`,
    suggestion: suggestions[0] || "Cost is well-optimized for this prompt length",
  };
}

function scoreClarity(text) {
  let score = 50;
  const reasons = [];
  const suggestions = [];

  const sentences = countSentences(text);
  const words = text.trim().split(/\s+/).length;
  const avgWordsPerSentence = sentences > 0 ? words / sentences : words;

  const hasImperative = IMPERATIVE_STARTERS.some(p => p.test(text.trim()));
  const hasBullets = /^[\s\-*•]\s/m.test(text);
  const hasNumbering = /^\d+[.)]/m.test(text);
  const hasQuestionWithoutContext = /\?/.test(text) && text.length < 60;
  const hasAmbiguousPronouns = /\b(it|this|that|they|them)\b/i.test(text) && !hasImperative;

  if (hasImperative)           { score += 20; }
  if (hasBullets || hasNumbering) { score += 10; }
  if (hasAmbiguousPronouns)    { score -= 10; reasons.push("Contains ambiguous pronouns"); suggestions.push("Replace 'it/this/they' with specific nouns"); }
  if (hasQuestionWithoutContext) { score -= 15; reasons.push("Question lacks sufficient context"); suggestions.push("Provide background before asking the question"); }
  if (avgWordsPerSentence > 30) { score -= 15; reasons.push("Sentences are too long"); suggestions.push("Break long sentences into shorter, clearer ones"); }

  return {
    score: clamp(score),
    reason: reasons[0] || "Prompt is clearly structured",
    suggestion: suggestions[0] || "Good clarity — starts with a clear action verb",
  };
}

function scoreComplexity(text) {
  const hasTechnical = TECHNICAL_TERMS.some(p => p.test(text));
  const tokens = estimateTokens(text);
  const nestedStructures = (text.match(/```[\s\S]+?```/g) || []).length;
  const hasMultiStep = /\b(first|then|next|finally|step \d|1\.|2\.|3\.)/i.test(text);

  let score = 30;
  if (hasTechnical)    score += 20;
  if (tokens > 300)    score += 15;
  if (nestedStructures > 0) score += 20;
  if (hasMultiStep)    score += 15;

  const level = score >= 80 ? "Expert" : score >= 60 ? "Advanced" : score >= 40 ? "Intermediate" : "Basic";

  return {
    score: clamp(score),
    reason: `${level} complexity — ${hasTechnical ? "contains technical terminology" : "uses general language"}`,
    level,
  };
}

// ── Main Export ───────────────────────────────────────────────────────────────

/**
 * @param {string} text — the raw prompt text
 * @returns {ScoreResult}
 */
export function scorePrompt(text) {
  if (!text || typeof text !== "string") {
    return null;
  }

  const trimmed = text.trim();
  if (trimmed.length < 3) return null;

  const quality    = scoreQuality(trimmed);
  const security   = scoreSecurity(trimmed);
  const cost       = scoreCost(trimmed);
  const clarity    = scoreClarity(trimmed);
  const complexity = scoreComplexity(trimmed);
  const tokens     = estimateTokens(trimmed);

  // Weighted overall: quality 35%, clarity 25%, security 20%, cost 20%
  const overall = clamp(
    Math.round(quality.score * 0.35 + clarity.score * 0.25 + security.score * 0.20 + cost.score * 0.20)
  );

  // Estimated success rate based on overall
  const estimatedSuccess = clamp(Math.round(overall * 0.9 + 10));

  return {
    overall,
    quality,
    security,
    cost,
    clarity,
    complexity,
    tokenEstimate: tokens,
    estimatedSuccess,
  };
}

/**
 * Returns a color hex for a given score (0-100)
 */
export function scoreColor(score) {
  if (score >= 80) return "#10b981"; // green
  if (score >= 60) return "#6366f1"; // indigo
  if (score >= 40) return "#f59e0b"; // amber
  return "#ef4444";                  // red
}

/**
 * Returns a label for a given score
 */
export function scoreLabel(score) {
  if (score >= 85) return "Excellent";
  if (score >= 70) return "Good";
  if (score >= 50) return "Fair";
  if (score >= 30) return "Weak";
  return "Poor";
}
