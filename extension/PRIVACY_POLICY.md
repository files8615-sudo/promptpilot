# Privacy Policy

**Effective Date:** May 3, 2026

## 1. Introduction
The Prompt Intelligence Platform browser extension ("the Extension") is built with enterprise-grade security and privacy as its core foundational principles. This policy outlines how data is handled, stored, and transmitted securely to ensure compliance with enterprise regulations and data protection standards.

## 2. Data Collection and Usage
We strictly adhere to the principle of least privilege regarding data access:
- **Prompt Data:** Text selected or entered on supported AI platforms is transmitted to the Prompt Intelligence API for analysis and optimization only when explicitly initiated by the user. 
- **Telemetry:** We collect minimal, anonymized telemetry strictly related to extension performance (e.g., latency, error rates, and compliance scoring) to ensure system reliability.
- **No Unrelated Data:** We do not track broader browsing history, collect telemetry outside of supported platforms, or access local files.

## 3. Data Storage and Cryptographic Integrity
To ensure your data remains secure on your device:
- **Session-Bound Encryption:** All sensitive tokens and active session data are encrypted at rest using AES-GCM (Advanced Encryption Standard with Galois/Counter Mode). 
- **Non-Extractable Keys:** Encryption keys are bound strictly to the active browsing session and are marked as non-extractable, ensuring memory-only isolation.
- **Garbage Collection:** Expired tokens and stale data are automatically purged via a continuous 24-hour garbage collection cycle, capping bounded storage growth and preventing session abuse.
- **Isolation:** We strictly avoid the use of `localStorage` or `sessionStorage` for sensitive credentials to prevent Cross-Site Scripting (XSS) exfiltration risks.

## 4. Third-Party Sharing
**We do not sell, rent, or lease any user data to third parties.**
Data is only transmitted to your configured Prompt Intelligence backend API via secure TLS (Transport Layer Security) channels. 

## 5. User Controls
Users retain full control over the extension's behavior:
- Features can be disabled on a per-site or global basis directly from the extension popup.
- Users can revoke sessions and trigger an immediate purge of local encrypted storage by logging out.

## 6. Security Defenses
The extension employs rigorous security measures:
- **Strict CSP Compliance:** We enforce a strict Content Security Policy, completely eliminating the use of inline scripts or `innerHTML` (preventing DOM-based XSS vulnerabilities).
- **Constant-Time Verification:** Internal cryptographic checks use timing-attack resilient operations to ensure robustness against side-channel analysis.

## 7. Updates
We may update this policy periodically to reflect platform enhancements or changes in regulatory requirements.

## Contact
For enterprise compliance inquiries or security reports, please contact the security team at your respective organization.
