# Contributing to PromptPilot

Start with a [bug report](https://github.com/files8615-sudo/promptpilot/issues/new/choose) or a short proposal describing the user problem. Check existing issues and pull requests first. For suspected vulnerabilities or exposed data, follow [SECURITY.md](SECURITY.md).

## Before writing code

This project is licensed under the [MIT License](LICENSE), Copyright (c) 2026 Omkar Khutwad. By contributing, you agree that your contributions will be licensed under the same terms. Include the origin and license of any proposed dependency, font, icon or copied snippet, and preserve third-party copyright notices.

Work from the revision you intend to change. Record `git rev-parse HEAD`, check `git status --short` and use a focused branch. Keep unrelated formatting, generated bundles, local databases and test sessions out of the patch. Use [the README](README.md) for setup.

## Reproduce and test

For a defect, provide the smallest synthetic input that reproduces it. Add a test that fails before the fix and passes afterward. Keep assertions about authentication, workspace isolation and data access intact.

Run the checks for the affected component from the repository root. Install each client's dependencies in its own directory with `npm --prefix <directory> ci` first.

| Area | Local checks |
| --- | --- |
| Prompt analyzer & compressor | `python -m pytest -q tests/test_prompt_generator_quality.py tests/test_prompt_compressor_safety.py` |
| Web client | `npm --prefix frontend run lint` and `npm --prefix frontend run build` |
| Browser extension | `npm --prefix extension test` |
| VS Code extension | `npm --prefix extension-vscode run typecheck` and `npm --prefix extension-vscode test` |

Use disposable local services. Keep production credentials out of test shells. Live, chaos and integration checks need explicit setup. Never run schema resets, load tests or payment requests against shared infrastructure to reproduce an issue.

## Prepare a pull request

- Describe the observed behavior, the intended behavior and why the change is scoped this way.
- List commands, runtime versions, results, skips and known failures. Distinguish mocked tests from real service checks.
- For a migration, describe the schema transition, compatibility with older clients and recovery if deployment stops halfway.
- For authentication or queue changes, test denial paths and stale requests after an account or workspace change.
- Inspect the staged diff privately. Run `git diff --cached --check` and, with Gitleaks installed, `gitleaks git --staged --redact=100 --config .gitleaks.toml`. Never post raw scanner output.

## Maintainer review

Reproduce the report on the stated revision, identify the affected component and record the next action. Review changes to data access, migrations, dependencies and workflows separately when possible. Before tagging a release, verify a clean checkout, review outstanding advisories and test the actual artifacts. Document regressions and recovery instructions in the release notes.
