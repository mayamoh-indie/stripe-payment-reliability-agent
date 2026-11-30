#!/usr/bin/env bash
# Loopback-only health checks; no event injection.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
for port in 8000 8001 8002; do
    if ! curl --silent --show-error --fail --max-time 5 --retry 3 --retry-connrefused "http://127.0.0.1:$port/healthz"; then
        echo "Health check failed on $port"
        exit 1
    fi
    echo " : port $port responded"
done
docker compose ps
docker compose exec -T db psql -U reliability -d reliability -v ON_ERROR_STOP=1 \
    -c 'SET search_path TO public;' -f - < sql/check-schema.sql
echo "All 11 expected application tables present"
echo "Liveness and database schema checks only; no end-to-end validation performed."
