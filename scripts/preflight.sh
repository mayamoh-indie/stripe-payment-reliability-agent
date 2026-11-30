#!/usr/bin/env bash
# Read-only: no deployments, network changes, secrets printed or payments created.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
command -v docker >/dev/null || { echo "Docker missing"; exit 1; }
docker compose version
docker info >/dev/null 2>&1 || { echo "Docker daemon unavailable to current user"; exit 1; }
[[ -f .env ]] || { echo "Create .env from .env.example and configure local credentials"; exit 1; }
if [[ "$(stat -c '%a' .env)" != "600" ]]; then
    echo "Restrict .env permissions with chmod 600 .env"
    exit 1
fi
# The PostgreSQL init file is a bind mount read as a different UID.
[[ -f sql/schema.sql && ! -L sql/schema.sql ]] || { echo "Missing or unsafe schema file"; exit 1; }
mode=$(stat -c '%a' sql/schema.sql)
if (( (8#$mode & 0004) == 0 )); then
    echo "PostgreSQL init schema needs read access: chmod 644 sql/schema.sql"
    exit 1
fi
docker compose config --quiet || { echo "Compose configuration invalid"; exit 1; }
if command -v stripe >/dev/null; then stripe version; else echo "Stripe CLI not installed (needed for genuine sandbox events)"; fi
echo "Preflight complete. Review loopback port availability and n8n network manually."
