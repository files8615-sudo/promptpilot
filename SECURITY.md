# Reporting security issues

Do not post credentials, exploit details, customer prompts, session state, database dumps or raw logs in public issues, pull requests or discussions.

## Private contact

Open [PromptPilot's Security tab](https://github.com/files8615-sudo/promptpilot/security). If GitHub offers **Report a vulnerability**, use that private form. If the button is unavailable, check the [owner's public profile](https://github.com/files8615-sudo) for an explicitly published private contact. If neither exists, request a private reporting channel without describing the problem publicly.

A dedicated security mailbox, response deadline and supported release series have yet to be confirmed. Include the affected commit or package version so the maintainer can establish scope.

## What to include privately

- Affected component, version or commit, runtime and operating system.
- Expected behavior, observed impact and the minimum permissions required.
- A minimal reproduction using synthetic data and accounts you control.
- For a suspected leak, the file path, commit and type of credential. Omit the credential itself.

Stop testing if you encounter another person's data. Avoid live billing, third-party targets and disruptive tests. Coordinate disclosure privately with the maintainer.

## Handling a leaked credential

Treat a disclosed secret as compromised. The owner should revoke or rotate it with the issuer, update affected deployments, invalidate affected sessions where appropriate and review access, usage and billing records. Check prior commits, CI logs, images, packages and cached artifacts for further copies. Removing a literal in a later commit does not invalidate it.

Coordinate any history rewrite with repository owners and collaborators. Record remediation evidence privately. Follow [GitHub's leaked-secret guidance](https://docs.github.com/en/code-security/tutorials/remediate-leaked-secrets/remediating-a-leaked-secret).

## Development safeguards

Keep runtime secrets in a private environment or secret manager. Browser and editor bundles can be inspected by their recipients. Limit client configuration to public values. Keep Playwright storage state, local archives, access tokens and signing keys out of both Git and container build contexts.

For an offline history scan with Gitleaks installed, run `gitleaks git --config .gitleaks.toml --redact=100 --log-opts=--all` in a full clone. Review findings privately. A clean scan cannot establish that credentials were never exposed.
