#!/bin/bash
set -e

echo "==================================================="
echo "🚀 Prompt Intelligence - 1-Command Dev Bootstrap"
echo "==================================================="

echo "1. Checking dependencies..."
command -v python3 >/dev/null 2>&1 || { echo >&2 "Python3 required. Aborting."; exit 1; }
command -v docker >/dev/null 2>&1 || { echo >&2 "Docker required. Aborting."; exit 1; }

echo "2. Setting up isolated virtual environment..."
python3 -m venv .venv
source .venv/bin/activate

echo "3. Installing dependencies..."
pip install -r requirements.txt

echo "4. Booting Platform Modules (Redis, Postgres, Prometheus)..."
docker-compose up -d

echo "5. Running Database Migrations..."
alembic upgrade head

echo "==================================================="
echo "✅ Bootstrap Complete!"
echo "Run 'prompt-intel ops' to access the command center."
echo "==================================================="
