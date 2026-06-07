.PHONY: help build up down logs shell db-shell worker-logs restart clean install-deps

# ── Default ───────────────────────────────────────────────
help:
	@echo ""
	@echo "  Prompt Intelligence System – Makefile Commands"
	@echo "  ==============================================="
	@echo ""
	@echo "  make build        – Build all Docker images"
	@echo "  make up           – Start the full stack (detached)"
	@echo "  make down         – Stop and remove containers"
	@echo "  make logs         – Tail logs for all services"
	@echo "  make api-logs     – Tail API service logs only"
	@echo "  make worker-logs  – Tail async worker logs only"
	@echo "  make restart      – Restart all services"
	@echo "  make shell        – Open a shell inside the API container"
	@echo "  make db-shell     – Open a psql shell inside the DB container"
	@echo "  make migrate      – Run Alembic database migrations"
	@echo "  make test         – Run the backend test suite"
	@echo "  make clean        – Remove containers, volumes, and images"
	@echo "  make install-deps – Install Python deps locally (no Docker)"
	@echo ""

# ── Docker Compose ────────────────────────────────────────
build:
	docker compose build --no-cache

up:
	docker compose up -d

down:
	docker compose down

restart:
	docker compose restart

logs:
	docker compose logs -f

api-logs:
	docker compose logs -f api

worker-logs:
	docker compose logs -f worker

# ── Database ──────────────────────────────────────────────
migrate:
	docker compose exec api alembic upgrade head

db-shell:
	docker compose exec db psql -U $${POSTGRES_USER:-appuser} prompt_intelligence

# ── Debugging ─────────────────────────────────────────────
shell:
	docker compose exec api /bin/sh

# ── Testing ───────────────────────────────────────────────
test:
	docker compose exec api python -m pytest tests/ -v --tb=short

# ── Local dev (without Docker) ────────────────────────────
install-deps:
	pip install -r requirements.txt

run-local:
	uvicorn api:app --host 0.0.0.0 --port 8000 --reload

run-worker:
	python scripts/run_v2_worker.py --queue fast

run-worker-fast:
	python scripts/run_v2_worker.py --queue fast

run-worker-v2:
	python scripts/run_v2_worker.py --queue fast

run-worker-v2-heavy:
	python scripts/run_v2_worker.py --queue heavy

run-worker-v2-optimization:
	python scripts/run_v2_worker.py --queue optimization

# ── Cleanup ───────────────────────────────────────────────
clean:
	docker compose down -v --rmi local
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -name "*.pyc" -delete 2>/dev/null || true
