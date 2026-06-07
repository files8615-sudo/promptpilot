import { describe, it, expect } from "vitest";
import { escapeHtml, hasUiRequirementsBlock, isUiContextPrompt, maybeInjectUiRequirements } from "../src/content/utils.js";

describe("escapeHtml", () => {
  it("escapes angle brackets and ampersands", () => {
    expect(escapeHtml("a<b>&c")).toBe("a&lt;b&gt;&amp;c");
  });
});

describe("maybeInjectUiRequirements", () => {
  it("returns empty when empty", () => {
    expect(maybeInjectUiRequirements("", false)).toBe("");
  });

  it("does not duplicate UI block when already present", () => {
    const withBlock = "Build a page\n\nUI Requirements:\n- foo";
    expect(maybeInjectUiRequirements(withBlock, true)).toBe(withBlock);
  });

  it("injects when forceUi is true", () => {
    const out = maybeInjectUiRequirements("hello", true);
    expect(out).toContain("UI Requirements:");
    expect(out.startsWith("hello")).toBe(true);
  });

  it("injects for UI context keywords", () => {
    const out = maybeInjectUiRequirements("design a landing page", false);
    expect(out).toContain("UI Requirements:");
  });
});

describe("isUiContextPrompt", () => {
  it("detects ecommerce", () => {
    expect(isUiContextPrompt("build an ecommerce site")).toBe(true);
  });

  it("returns false for generic text", () => {
    expect(isUiContextPrompt("write a poem")).toBe(false);
  });
});

describe("hasUiRequirementsBlock", () => {
  it("detects header case-insensitively", () => {
    expect(hasUiRequirementsBlock("x\nui requirements:\ny")).toBe(true);
  });
});
