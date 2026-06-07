# Prompt Intelligence System

A full-stack AI-powered prompt optimization platform with React frontend, FastAPI backend, PostgreSQL database, and support for multiple LLMs (OpenAI GPT and Groq).

Current release: v2.1.0 (2026-04-20). See [RELEASE_NOTES.md](RELEASE_NOTES.md) for the hardening changelog.

## 🚀 Features

- **Smart Prompt Analysis**: Automatically detects task types, domains, and missing context
- **Intelligent Enhancement**: Generates clarifying questions and structured prompts
- **Quality Scoring**: Evaluates prompt completeness and effectiveness (0-10 scale)
- **Iterative Optimization**: Multi-iteration improvement for maximum prompt quality
- **Multiple LLM Support**: OpenAI GPT-4 and Groq Mixtral integration
- **Database Persistence**: PostgreSQL storage for analyses and user feedback
- **Modern Web UI**: React + Tailwind CSS frontend
- **REST API**: FastAPI-based backend with comprehensive endpoints
- **User Feedback**: Rating and improvement suggestions system

## 🏗️ Architecture

- **Frontend**: React 18 + Tailwind CSS + Vite
- **Backend**: FastAPI + Python 3.8+
- **Database**: PostgreSQL
- **LLMs**: OpenAI GPT-4, Groq Mixtral-8x7B
- **ORM**: SQLAlchemy

## 📋 Prerequisites

- Node.js 16+ and npm
- Python 3.8+
- PostgreSQL database
- API keys for OpenAI and/or Groq (optional but recommended)

## 🛠️ Setup

### 1. Clone and Install Dependencies

```bash
# Install Python dependencies
pip install -r requirements.txt

# Install Node.js dependencies
cd frontend
npm install
cd ..
```

### 2. Database Setup

Create a PostgreSQL database and update your environment variables:

```bash
# Set environment variables
export DATABASE_URL="postgresql://username:password@localhost/prompt_intelligence"

# Initialize database
python init_db.py
```

### 3. API Keys (Optional but Recommended)

Create a `.env` file in the root directory:

```env
# Database
DATABASE_URL=postgresql://username:password@localhost/prompt_intelligence

# LLM APIs (at least one required for enhancement features)
OPENAI_API_KEY=your_openai_api_key_here
GROQ_API_KEY=your_groq_api_key_here

# Optional: Specify default models
OPENAI_MODEL=gpt-4
GROQ_MODEL=mixtral-8x7b-32768
```

### 4. Start the Backend

```bash
# Start FastAPI server
python api.py
```

The API will be available at `http://localhost:8000`

### 5. Start the Frontend

```bash
# In a new terminal
cd frontend
npm run dev
```

The frontend will be available at `http://localhost:5173`

### 6. Chrome Extension (Popup)

Build and load the extension popup:

```bash
cd extension
cp .env.example .env
# set VITE_SUPABASE_URL, VITE_SUPABASE_ANON_KEY, and VITE_API_BASE_URL (use http://127.0.0.1:8000 to match `python api.py`, then npm run build)
npm install
npm run build
```

Then load the built extension in Chrome:

1. Open `chrome://extensions`
2. Enable **Developer mode**
3. Click **Load unpacked**
4. Select `extension/dist`

Backend CORS for extension requests:

- Add your extension origin to `.env`:
  - `ALLOWED_EXTENSION_ORIGINS=chrome-extension://<your_extension_id>`
- Restart the FastAPI backend after updating environment variables.

## How to Upgrade to 10/10

For web/app/ecommerce prompt requests, the generator now injects a canonical `UI Requirements` section with:

- React + Tailwind + shadcn/ui stack
- Required pages (Home, Category, Product Detail, Cart, Checkout)
- Amazon + Apple inspired clean conversion-focused direction
- 12-column responsive grid
- Mobile-first behavior (375px to 1440px)
- LCP target below 2.5s

Behavior rules:

- Conditional by default: injected only for web/app/ecommerce contexts.
- Force-include toggle: available in popup and inline assistant controls.
- Dedupe safe: the section is inserted at most once.

Validation scenarios:

1. Ecommerce request -> `UI Requirements` appears exactly once.
2. Generic non-UI request -> `UI Requirements` omitted by default.
3. Force toggle enabled -> `UI Requirements` appears even for non-UI requests.
4. Inline stream, fallback HTTP, quick chips, and popup analyze all follow the same policy.

## 🎯 Usage

### Web Interface

1. Open `http://localhost:5173` in your browser
2. Enter your prompt in the main text area
3. Configure advanced options (audience, format, tone, etc.)
4. Enable optimization for iterative improvement
5. Click "Analyze Prompt" to get results

### API Usage

#### Analyze a Prompt
```bash
curl -X POST "http://localhost:8000/analyze-prompt" \
     -H "Content-Type: application/json" \
     -d '{
       "raw_prompt": "build a website",
       "audience": "small business owners",
       "enable_optimization": true
     }'
```

#### Submit Feedback
```bash
curl -X POST "http://localhost:8000/feedback" \
     -H "Content-Type: application/json" \
     -d '{
       "analysis_id": 1,
       "rating": 5,
       "feedback_text": "Excellent analysis!",
       "improvement_suggestions": ["Add more examples"]
     }'
```

#### Get Analytics
```bash
curl -X GET "http://localhost:8000/analytics"
```

## 🔧 API Endpoints

- `POST /analyze-prompt` - Analyze and enhance prompts
- `GET /health` - System health check
- `POST /feedback` - Submit user feedback
- `GET /analytics` - Get usage analytics
- `GET /analyses/{id}` - Get specific analysis

## 🧪 Testing

### Backend Tests
```bash
# Test API endpoints
python -c "
import requests
response = requests.get('http://localhost:8000/health')
print('Health:', response.json())
"
```

### Frontend Tests
```bash
cd frontend
npm run build  # Test production build
```

### High-Traffic Validation

Use the scripted load harness in `loadtest/`:

```powershell
# One-command Windows bootstrap (installs k6 if missing, validates Docker, runs matrix)
powershell -ExecutionPolicy Bypass -File .\loadtest\bootstrap_windows.ps1
```

```powershell
# 1) Start dependencies
docker compose up -d db redis api worker

# 2) Run full matrix (smoke/baseline/stress/spike/soak)
powershell -ExecutionPolicy Bypass -File .\loadtest\run_matrix.ps1 -Profile all

# 3) Collect infra metrics snapshots during load
powershell -ExecutionPolicy Bypass -File .\loadtest\collect_metrics.ps1 -DurationSeconds 600 -IntervalSeconds 10

# 4) Inject controlled failures and verify recovery
powershell -ExecutionPolicy Bypass -File .\loadtest\fault_injection.ps1
```

Artifacts are written to `loadtest/results/`. Summarize outcomes in `loadtest/report_template.md`.

For integrated functional + high-traffic validation with SLO gates (local Docker, 1000 RPS profile), use `tests/load/`:

```powershell
# Functional checks only
python .\run_all_tests.py

# Functional checks + ramp/spike/soak high-traffic suite
python .\run_all_tests.py --with-load
```

See `tests/load/README.md` for config and artifacts.

## 🚀 Deployment

### Backend Deployment
```bash
# Using uvicorn
uvicorn api:app --host 0.0.0.0 --port 8000

# Or with gunicorn
gunicorn api:app -w 4 -k uvicorn.workers.UvicornWorker
```

### Frontend Deployment
```bash
cd frontend
npm run build
# Serve the dist/ folder with any static server
```

### Docker (Optional)
```dockerfile
# Dockerfile example
FROM python:3.11
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
EXPOSE 8000
CMD ["python", "api.py"]
```

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Add tests if applicable
5. Submit a pull request

## 📄 License

MIT License - see LICENSE file for details.

## 🙏 Acknowledgments

- OpenAI for GPT models
- Groq for fast inference
- FastAPI and React communities

1. Create a virtual environment.
2. Install dependencies:

```powershell
pip install -r requirements.txt
```

3. Optional: enable OpenAI enhancement.

```powershell
Copy-Item .env.example .env
```

Then add your real API key to `.env`.

If you do not add an API key, the project still works in heuristic mode.

## Run

### CLI Mode

Interactive mode:

```powershell
python main.py
```

Command-line mode:

```powershell
python main.py --prompt "build a website" --audience "small business owners"

With optimization enabled:

```powershell
python main.py --prompt "make a plan" --enable-optimization
```
```

### API Mode

Start the FastAPI server:

```powershell
python api.py
```

Run the test script:

```powershell
python test_api.py
```

The API will be available at `http://localhost:8000`

#### API Endpoints

- `GET /` - API information
- `GET /health` - Health check
- `POST /analyze-prompt` - Analyze and enhance a prompt

Example API request:

```bash
curl -X POST "http://localhost:8000/analyze-prompt" \
     -H "Content-Type: application/json" \
     -d '{
       "raw_prompt": "write a marketing email",
       "audience": "potential customers",
       "output_format": "email draft",
       "tone": "persuasive"
     }'
```

`/analyze-prompt` now returns a `mode_compliance` object for FAST/PRO/ARCHITECT enforcement:

```json
{
  "best_prompt": "...",
  "analysis": {
    "task_type": "planning_strategy",
    "level_badge": "🟢",
    "suggested_mode": "pro"
  },
  "mode_compliance": {
    "mode_selected": "pro",
    "mode_effective": "pro",
    "compliance_passed": true,
    "compliance_score": 100.0,
    "retry_attempted": true,
    "retry_improved": true,
    "failed_rules": [],
    "rule_results": {
      "sections_ge_3": true,
      "includes_assumptions": true,
      "includes_implementation_detail": true,
      "decision_explained": true
    }
  },
  "compression_report": {
    "tokens_before": 220,
    "tokens_after": 141,
    "reduction_pct": 35.9,
    "cost_saved_inr": 0.0237
  },
  "predictability_report": {
    "consistency_pct": 84,
    "hallucination_risk": "medium",
    "structure_reliability": "high"
  },
  "auto_fix_report": {
    "enabled": true,
    "attempts": 2,
    "final_compliance_score": 96.0
  }
}
```

Frontend integration guidance:

- If `compliance_passed` is `true`, show a pass badge.
- If `compliance_passed` is `false`, show warning state and render `failed_rules` (first 2-3 items).
- If `retry_attempted` is `true`, indicate hybrid enforcement occurred.
- If `retry_attempted` is `true` and `retry_improved` is `false`, keep output visible but label as "non-compliant".
- Show `compression_report` as `Saved X% tokens -> INR saved`.
- Show `predictability_report` as consistency/hallucination/structure reliability.
- If `auto_fix_report.enabled`, show attempts and final compliance score.

ARCHITECT-specific requirements (latest hardening):

- `route_logic_defined`: Output must explicitly define when `FAST` vs `PRO` vs `ARCHITECT` triggers (decision criteria/thresholds).
- `compression_rule_defined`: Output must define prompt compression policy with both:
  - measurable reduction target (e.g. `35-45%` token reduction), and
  - compression method (e.g. dedupe + sentence fusion + section caps).

Direct command mode:

```powershell
python main.py --prompt "Make a better prompt for a chatbot that explains Python loops" --audience "beginner students" --output-format "step-by-step guide" --constraints "use simple language; include examples"
```

JSON output:

```powershell
python main.py --prompt "Write a marketing email for my product" --json
```

## Real-world working process

Use this agent in front of your chatbot:

1. User writes a rough prompt.
2. Your app sends that prompt to this suggestion agent.
3. The agent improves the prompt and checks for gaps.
4. The improved prompt is sent to the chatbot model.
5. The chatbot response is shown to the user.
6. User feedback is stored for future prompt improvements.

## Next production upgrades

- Add FastAPI for web integration.
- Save prompt history in a database.
- Add user profiles so prompts are personalized.
- Add domain templates for coding, business, sales, and education.
- Add a critic pass that reviews the prompt before final use.
