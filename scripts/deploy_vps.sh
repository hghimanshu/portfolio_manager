#!/usr/bin/env bash
# Idempotent Phase 8 production deploy/update script for a Linux VPS.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

if [[ ! -f ".env" ]]; then
  echo "ERROR: .env not found in ${REPO_ROOT}. Copy .env.example and populate secrets first."
  exit 1
fi

if ! grep -qE '^TELEGRAM_ALLOWED_USER_IDS=[0-9]+' .env; then
  echo "ERROR: TELEGRAM_ALLOWED_USER_IDS must be set in .env (fail-closed security policy)."
  exit 1
fi

echo "==> Building & starting Investment OS (production override)..."
docker compose -f docker-compose.yml -f docker-compose.prod.yml up --build -d

echo "==> Waiting for PostgreSQL & API..."
sleep 5

echo "==> Running idempotent DB init & tax_rules seed..."
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T api python -m investment_os.db.init_db

echo "==> Verifying /health endpoint..."
curl -fsS http://127.0.0.1:8000/health && echo ""
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
echo "==> Investment OS 24/7 Cloud Deployment is LIVE."
