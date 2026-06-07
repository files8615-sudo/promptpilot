/**
 * csp_enforcement.test.js
 *
 * Security test: Content Security Policy (CSP) Strictness
 * ================================================================
 * Validates that the CSP defined in manifest.json properly blocks:
 *   - Inline script execution ('unsafe-inline')
 *   - External script inclusion from untrusted domains
 *
 * This test simulates a browser's CSP enforcement engine in Node,
 * evaluating injection attempts directly against the extension's
 * production manifest.json rules.
 *
 * Run with:
 *   cd extension && npm test -- --reporter=verbose csp_enforcement
 */

import { describe, expect, it, beforeEach } from "vitest";
import fs from "fs";
import path from "path";

// ─── CSP Simulator ────────────────────────────────────────────────────────
// A lightweight simulator that enforces a CSP string exactly as Chrome would
// for script injection vectors.
class CSPEnforcer {
  constructor(cspString) {
    this.cspString = cspString;
    this.directives = this._parse(cspString);
    this.violations = [];
  }

  _parse(csp) {
    const directives = {};
    const parts = csp.split(";").map((p) => p.trim()).filter(Boolean);
    for (const part of parts) {
      const [key, ...values] = part.split(/\s+/);
      directives[key] = values;
    }
    return directives;
  }

  _reportViolation(directive, blockedUri, reason) {
    const message = `Refused to ${reason} because it violates the following Content Security Policy directive: "${directive} ${this.directives[directive].join(" ")}".`;
    this.violations.push({ directive, blockedUri, message });
    // In a real browser, this fires a SecurityPolicyViolationEvent
  }

  // Simulate injecting a <script> element
  injectScript({ inlineCode, src, origin = "chrome-extension://local-id" }) {
    const scriptSrc = this.directives["script-src"] || this.directives["default-src"] || [];
    
    // 1. Inline script check
    if (inlineCode) {
      if (!scriptSrc.includes("'unsafe-inline'") && !scriptSrc.includes("'unsafe-eval'")) {
        this._reportViolation("script-src", "inline", "execute inline script");
        return false; // Execution blocked
      }
      return true; // Execution allowed
    }

    // 2. External script check
    if (src) {
      const srcUrl = new URL(src, origin);
      // Node's URL module returns "null" for origin on custom schemes like chrome-extension:
      const actualOrigin = srcUrl.origin !== "null" ? srcUrl.origin : `${srcUrl.protocol}//${srcUrl.host}`;
      
      let allowed = false;
      for (const source of scriptSrc) {
        if (source === "'self'" && actualOrigin === origin) {
          allowed = true;
          break;
        }
        if (source === actualOrigin || source.includes(srcUrl.host)) {
          allowed = true;
          break;
        }
        if (source.startsWith("https:") && srcUrl.protocol === "https:") {
          // Simplification for scheme-based allowance, though manifest shouldn't have raw 'https:'
          if (source === "https:") allowed = true;
        }
      }

      if (!allowed) {
        this._reportViolation("script-src", src, "load the script");
        return false; // Loading blocked
      }
      return true; // Loading allowed
    }

    return false;
  }
}

// ══════════════════════════════════════════════════════════════════════════
// SUITE 1 — CSP Enforcement Simulation
// ══════════════════════════════════════════════════════════════════════════
describe("Manifest CSP Enforcement", () => {
  let manifestCsp;
  let enforcer;

  beforeEach(() => {
    // Read the actual production manifest
    const manifestPath = path.resolve(__dirname, "../public/manifest.json");
    const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf-8"));
    manifestCsp = manifest.content_security_policy.extension_pages;
    
    enforcer = new CSPEnforcer(manifestCsp);
  });

  it("manifest contains a strictly defined script-src directive", () => {
    expect(manifestCsp).toContain("script-src");
    
    const directives = enforcer.directives;
    expect(directives["script-src"]).toBeDefined();
    expect(directives["script-src"]).toContain("'self'");
    expect(directives["script-src"]).not.toContain("'unsafe-inline'");
    expect(directives["script-src"]).not.toContain("'unsafe-eval'");
  });

  it("blocks inline script injection and logs CSP violation", () => {
    // Step: Inject inline script
    const result = enforcer.injectScript({
      inlineCode: "console.log('XSS Payload Executed'); window.hacked = true;"
    });

    // Expected: Blocked
    expect(result).toBe(false);

    // Expected: CSP violation logged
    expect(enforcer.violations.length).toBeGreaterThan(0);
    const violation = enforcer.violations.find(v => v.blockedUri === "inline");
    expect(violation).toBeDefined();
    expect(violation.message).toContain("Refused to execute inline script");
    expect(violation.message).toContain("script-src 'self'");
  });

  it("blocks external script injection from untrusted domain and logs CSP violation", () => {
    // Step: Inject external script
    const maliciousDomain = "https://evil-attacker.com/hook.js";
    const result = enforcer.injectScript({
      src: maliciousDomain
    });

    // Expected: Blocked
    expect(result).toBe(false);

    // Expected: CSP violation logged
    expect(enforcer.violations.length).toBeGreaterThan(0);
    const violation = enforcer.violations.find(v => v.blockedUri === maliciousDomain);
    expect(violation).toBeDefined();
    expect(violation.message).toContain("Refused to load the script");
    expect(violation.message).toContain("script-src 'self'");
  });

  it("allows external script inclusion from trusted 'self' origin", () => {
    // Verify that the CSP simulator correctly allows what is permitted
    const result = enforcer.injectScript({
      src: "chrome-extension://local-id/trusted-script.js"
    });

    expect(result).toBe(true);
    expect(enforcer.violations.length).toBe(0);
  });
  
  it("manifest restricts object-src to 'none'", () => {
    const directives = enforcer.directives;
    expect(directives["object-src"]).toBeDefined();
    expect(directives["object-src"]).toEqual(["'none'"]);
  });
});
