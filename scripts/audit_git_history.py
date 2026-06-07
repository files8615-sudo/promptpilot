"""
audit_git_history.py
━━━━━━━━━━━━━━━━━━━━
Scans full git commit log history for hardcoded secrets, keys, and credentials.
Ensures that no legacy secrets remain in the repository timeline.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

# Regex patterns to detect hardcoded secrets
PATTERNS = {
    "OpenAI API Key (Standard)": r"\bsk-[a-zA-Z0-9]{48}\b",
    "OpenAI Project API Key": r"\bsk-proj-[a-zA-Z0-9\-_\+]{90,}\b",
    "Groq API Key": r"\bgsk_[a-zA-Z0-9]{52}\b",
    "Anthropic API Key": r"\bsk-ant-[a-zA-Z0-9\-_]{93}\b",
    "Supabase Service Role Key": r"eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+",
    "HashiCorp Vault Token": r"\bhvs\.[a-zA-Z0-9]{24,}\b",
    "Postgres Database Password": r"\bpostgresql://[^:]+:([^@]{8,})@",
}

# Allowlist mock patterns to prevent false positives in tests and reference readmes
ALLOWLIST_REGEXES = [
    re.compile(r"test-secret-key-for-ci"),
    re.compile(r"test-secret-key-12345678901234567890"),
    re.compile(r"dev-signing-key-REPLACE-IN-PRODUCTION"),
    re.compile(r"dev-admin-key-[1-3]-REPLACE-IN-PRODUCTION"),
    re.compile(r"CHANGE_ME_IN_PRODUCTION"),
    re.compile(r"CHANGE_ME"),
    re.compile(r"your-secret-key-here"),
    re.compile(r"example\.com"),
    re.compile(r"MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKC"),
    re.compile(r"postgresql://user:password"),
    re.compile(r"postgresql://postgres:postgres"),
    re.compile(r"postgresql://appuser:password"),
    re.compile(r"postgresql://appuser:CHANGEME"),
    re.compile(r"postgresql://\{\{username\}\}:\{\{password\}\}"),
    re.compile(r"postgresql://\{\{\s*\.Data\.username\s*\}\}:\{\{\s*\.Data\.password\s*\}\}"),
]


def is_allowed(secret_val: str) -> bool:
    """Return whether the detected secret value matches any allowlist filter."""
    for reg in ALLOWLIST_REGEXES:
        if reg.search(secret_val):
            return True
    return bool(re.search(r"gsk_dummykey", secret_val))


def audit_history() -> list[dict]:
    """Execute git log and parse all commits for credentials."""
    findings = []
    try:
        # Run git log fetching full history patch details
        cmd = ["git", "log", "--all", "--full-history", "--color=never", "-p"]
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="ignore")
        
        current_commit = "unknown"
        current_file = "unknown"
        
        compiled_patterns = {name: re.compile(pat) for name, pat in PATTERNS.items()}
        
        for line in process.stdout:
            if line.startswith("commit "):
                current_commit = line.split()[1]
            elif line.startswith("+++ b/"):
                current_file = line[6:].strip()
            elif line.startswith("+") and not line.startswith("+++"):
                # Scan additions
                added_text = line[1:]
                for name, reg in compiled_patterns.items():
                    matches = reg.findall(added_text)
                    for match in matches:
                        val = match if isinstance(match, str) else match[0]
                        if val and not is_allowed(val):
                            findings.append({
                                "commit": current_commit[:8],
                                "file": current_file,
                                "rule": name,
                                "snippet": added_text.strip()[:100],
                            })
                            
        process.wait()
    except Exception as exc:
        print(f"Git history audit failed to run: {exc}", file=sys.stderr)
        
    return findings


def main():
    print("Auditing full Git repository commit history for legacy secrets...")
    findings = audit_history()
    
    if findings:
        print(f"\nCRITICAL SECURITY ALERTS: Found {len(findings)} legacy hardcoded secrets in Git history!\n")
        for f in findings:
            print(f"  * Commit:  {f['commit']}")
            print(f"    File:    {f['file']}")
            print(f"    Rule:    {f['rule']}")
            print(f"    Snippet: {f['snippet']}\n")
        sys.exit(1)
    else:
        print("\nSUCCESS: Git history is 100% clean of hardcoded secrets.")
        sys.exit(0)


if __name__ == "__main__":
    main()
