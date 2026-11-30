#!/usr/bin/env bash
# Start only DB, webhook API, diagnostic API and operations API.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
bash scripts/preflight.sh
docker compose up -d --build db api
docker compose exec -T api python -c 'from app.main import initialize; initialize()'
docker compose --profile agent --profile ops up -d --build agent ops
echo "Core services started. No dispatch, notification or Stripe requests launched."
echo "Run bash scripts/check-local.sh, then configure n8n using docs/deployment.md."
