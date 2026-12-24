# PromptPilot

PromptPilot helps turn a rough request into a structured prompt. Its Python analyzer identifies likely tasks and missing context. Its composer uses the audience, constraints and requested output format to draft instructions you can review before sending anything to a model.

The offline example works without a service account, a database or a model key. The hosted workflow adds authentication, workspace selection, queued analysis and provider calls.

**Development status** — The service and clients are under active development. Use synthetic data and disposable development services. Review [security guidance](SECURITY.md) and the [MIT License](LICENSE) before deploying or redistributing anything.

## Try the prompt composer offline

Use Python 3.11. Run these commands from a checkout of [PromptPilot](https://github.com/files8615-sudo/promptpilot). In Windows PowerShell, activate with `.\.venv\Scripts\Activate.ps1` or call the virtual environment's Python directly.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install "pydantic==2.8.2"
```

Paste this example into Python while your working directory is the repository root.

```python
from domain.models import PromptRequest
from services.analyzer import HeuristicPromptAnalyzer
from services.composer import PromptComposer

request = PromptRequest(
    raw_prompt="Explain how a Python dictionary works",
    audience="beginning programmers",
    output_format="a short lesson with one example",
)
analysis = HeuristicPromptAnalyzer().analyze(request)
print(analysis.task_type, analysis.missing_fields)
print(PromptComposer().compose_best_prompt(request, analysis))
```

This offline example was verified locally on Python 3.11.9 without a database, Redis, or API keys. Look for the primary objective, target audience and missing context. With this input, the keyword `Python` leads the analyzer to select `software_build` even though the request is educational. Check the role and assumptions before reusing the result.

## How the components fit together

| Component | Responsibility |
| --- | --- |
| [Analyzer](services/analyzer.py), [composer](services/composer.py) and [evaluator](services/evaluator.py) | Classify the request, construct prompt variants and evaluate them. Scores are guidance. |
| [FastAPI application](api.py) and [jobs router](routers/jobs.py) | Handle authentication, organization context, admission checks and job status. |
| [Database models](database/models.py) and [migrations](alembic/) | Store application records through SQLAlchemy and manage PostgreSQL schema changes. |
| [Queue](services/task_queue.py) and [worker](workers/arq_worker.py) | Dispatch work through Redis to fast, heavy or optimization queues. |
| [Web client](frontend/) | React and Vite interface for optimization, history and workspace selection. |
| [Browser extension](extension/) and [VS Code extension](extension-vscode/) | Separate client implementations with their own manifests and tests. |
| [Enterprise console](enterprise_console_ui/) | Separate Next.js application. Its deployment and data connections need independent verification. |

## Run a development stack

Start with a trusted local checkout. Use Python 3.11, PostgreSQL, Redis, npm and a current Node.js LTS runtime. Review pinned dependencies and advisories before running network services.

Use [.env.example](.env.example) as a reference for backend settings (`DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`, `AUDIT_LOG_HMAC_SECRET`, `AEGIS_MASTER_KEY`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `ALLOWED_ORIGINS`, and optional provider keys such as `OPENAI_API_KEY` or `GROQ_API_KEY`). Supply values through your process environment or a private untracked `.env` file. Never commit runtime secrets or place service-role or model keys in browser or editor client configuration.

Review [settings](config/settings.py) and [startup checks](secure_config.py) for feature-specific requirements. Leave test, chaos and load-test bypass flags off when serving requests.

## Test locally

From the repository root with backend dependencies installed in a clean shell (without production credentials):

```sh
python -m pytest -q tests/test_prompt_generator_quality.py tests/test_prompt_compressor_safety.py
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for client test commands, reporting expectations and review guidance.

## Limitations

- Keyword-based classification can miss context. Provider behavior, latency, cost and quality depend on the request and configuration.
- Authenticated jobs require a valid session, workspace membership, quota and a consumer for the assigned queue. The offline example exercises none of those services.
- Full-stack setup, deployment, client builds and extension releases have not been verified end to end on this baseline.
- Known issues on this baseline include a SQLite `aiosqlite` test-fixture error (`command_timeout` in `database/models.py`) and legacy audit/example docs that are being cleaned up.
- Older audit reports and setup notes describe different revisions. Review the code and tests for your checkout before relying on them.

## Contributing

Use the issue templates for reproducible bugs and scoped improvements. Read [CONTRIBUTING.md](CONTRIBUTING.md) before submitting changes. Report sensitive problems privately using [SECURITY.md](SECURITY.md).

## License

Licensed under the [MIT License](LICENSE), Copyright (c) 2026 Omkar Khutwad, covering project-owned components (including `frontend/`, `extension/`, `extension-vscode/`, and `enterprise_console_ui/`). Existing third-party copyright notices and license obligations remain in effect for their respective dependencies and assets.
