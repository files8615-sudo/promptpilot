#!/usr/bin/env bash
# run_e2e.sh — Local E2E runner that mirrors the CI pipeline exactly.
# Usage:
#   bash scripts/run_e2e.sh
#   bash scripts/run_e2e.sh --headed          # open browser during test
#   bash scripts/run_e2e.sh --spec <file>     # run a specific spec file

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRONTEND="$ROOT/frontend"

# ── Defaults ──────────────────────────────────────────────────────────────────
HEADED_FLAG=""
SPEC="tests/e2e/full_user_flow.spec.js"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --headed)     HEADED_FLAG="--headed"; shift ;;
    --spec)       SPEC="$2";              shift 2 ;;
    *)            echo "Unknown flag: $1"; exit 1 ;;
  esac
done

# ── Environment ────────────────────────────────────────────────────────────────
export TEST_MODE=true
export E2E_AUTH_TOKEN=dummy
export VITE_API_BASE_URL=http://localhost:5000

BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  echo ""
  echo "🧹 Cleaning up..."
  [[ -n "$BACKEND_PID" ]]  && kill "$BACKEND_PID"  2>/dev/null || true
  [[ -n "$FRONTEND_PID" ]] && kill "$FRONTEND_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# ── 1. Flask mock backend ─────────────────────────────────────────────────────
echo "🐍 Starting Flask mock backend on :5000..."
(cd "$ROOT" && python test_route_fixed.py) &
BACKEND_PID=$!

echo -n "   Waiting for backend"
for i in $(seq 1 30); do
  if curl -sf http://localhost:5000/v2/jobs/analyze \
        -X POST -H "Content-Type: application/json" \
        -d '{"raw_prompt":"ping"}' > /dev/null 2>&1; then
    echo " ✓"
    break
  fi
  echo -n "."
  sleep 1
done

# ── 2. Vite dev server ────────────────────────────────────────────────────────
echo "⚡ Starting Vite dev server on :5173..."
(cd "$FRONTEND" && npm run dev) &
FRONTEND_PID=$!

echo -n "   Waiting for frontend"
for i in $(seq 1 30); do
  if curl -sf http://localhost:5173 > /dev/null 2>&1; then
    echo " ✓"
    break
  fi
  echo -n "."
  sleep 1
done

# ── 3. Playwright ──────────────────────────────────────────────────────────────
echo ""
echo "🎭 Running Playwright: $SPEC $HEADED_FLAG"
echo "─────────────────────────────────────────"
cd "$FRONTEND"
npx playwright test "$SPEC" $HEADED_FLAG

echo ""
echo "✅ E2E suite complete."
