import os

# ── Routing Weights (0.0 to 1.0) ─────────────────────────────────────────────
# These govern the hybrid scoring formula in routing_engine/engine.py.
# Per-plan routing mixes are defined in services/plan_config.py.
W_LATENCY = float(os.getenv("ROUTING_W_LATENCY", "0.3"))
W_COST    = float(os.getenv("ROUTING_W_COST",    "0.2"))
W_QUALITY = float(os.getenv("ROUTING_W_QUALITY", "0.5"))

# ── Model Metrics Registry ────────────────────────────────────────────────────
# latency: typical p50 response time in milliseconds
# cost:    blended price per 1M tokens in USD (fallback — use
#          costing.PROVIDER_COSTS_USD_PER_1M for accurate input/output split)
# quality: internal benchmark score 1-10
MODEL_METRICS = {
    # ── Groq ──────────────────────────────────────────────────────────────────
    "llama-3.3-70b-versatile": {"provider": "groq",   "latency": 120,  "cost": 0.59,  "quality": 8.5},
    "llama-3.1-8b-instant":    {"provider": "groq",   "latency": 80,   "cost": 0.05,  "quality": 7.0},
    # ── Google ────────────────────────────────────────────────────────────────
    "gemini-2.0-flash":        {"provider": "gemini", "latency": 250,  "cost": 0.075, "quality": 8.2},
    "gemini-1.5-flash":        {"provider": "gemini", "latency": 300,  "cost": 0.075, "quality": 8.0},
    "gemini-1.5-pro":          {"provider": "gemini", "latency": 700,  "cost": 3.50,  "quality": 9.2},
    # ── Anthropic ─────────────────────────────────────────────────────────────
    "claude-haiku-3-5":              {"provider": "claude", "latency": 300,  "cost": 0.25,  "quality": 8.8},
    "claude-3-haiku-20240307":       {"provider": "claude", "latency": 300,  "cost": 0.25,  "quality": 8.0},
    "claude-3-5-sonnet-20241022":    {"provider": "claude", "latency": 900,  "cost": 3.00,  "quality": 9.8},
    # ── OpenAI ────────────────────────────────────────────────────────────────
    "gpt-4o-mini":             {"provider": "openai", "latency": 400,  "cost": 0.15,  "quality": 8.5},
    "gpt-4o":                  {"provider": "openai", "latency": 800,  "cost": 5.00,  "quality": 9.8},
    "gpt-4":                   {"provider": "openai", "latency": 5000, "cost": 30.0,  "quality": 10.0},
    "gpt-3.5-turbo":           {"provider": "openai", "latency": 1200, "cost": 0.50,  "quality": 7.5},
}

# ── Default Routing ───────────────────────────────────────────────────────────
DEFAULT_PROVIDER = os.getenv("DEFAULT_PROVIDER", "groq")
DEFAULT_MODEL    = os.getenv("DEFAULT_MODEL",    "llama-3.3-70b-versatile")
