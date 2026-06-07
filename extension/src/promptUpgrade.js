export const UI_REQUIREMENTS_HEADER = "UI Requirements:";

export const UI_REQUIREMENTS_BLOCK = [
  UI_REQUIREMENTS_HEADER,
  "- Framework: React + Tailwind + shadcn/ui",
  "- Pages: Home, Category, Product Detail, Cart, Checkout",
  "- Design: Inspired by Amazon + Apple (clean + conversion-focused)",
  "- Grid: 12-column responsive system",
  "- Mobile-first (375px -> 1440px)",
  "- Performance: LCP < 2.5s"
].join("\n");

const UI_CONTEXT_PATTERNS = [
  /\bwebsite\b/i,
  /\bweb app\b/i,
  /\becommerce\b/i,
  /\bonline store\b/i,
  /\blanding page\b/i,
  /\bproduct page\b/i,
  /\bcheckout\b/i,
  /\bui\b/i,
  /\bux\b/i
];

export function hasUiRequirementsBlock(promptText) {
  return promptText.toLowerCase().includes(UI_REQUIREMENTS_HEADER.toLowerCase());
}

export function isUiContextPrompt(promptText) {
  return UI_CONTEXT_PATTERNS.some((pattern) => pattern.test(promptText || ""));
}

export function maybeInjectUiRequirements(promptText, forceInclude = false) {
  const source = (promptText || "").trim();
  if (!source) return source;
  if (hasUiRequirementsBlock(source)) return source;
  if (!forceInclude && !isUiContextPrompt(source)) return source;
  return `${source}\n\n${UI_REQUIREMENTS_BLOCK}`;
}
