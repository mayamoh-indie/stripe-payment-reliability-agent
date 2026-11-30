#!/usr/bin/env bash
# Read-only Stripe CLI, receiver and database snapshot for Step 34.1.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

listeners=0
for cmdline in /proc/[0-9]*/cmdline; do
    args=()
    if ! { mapfile -d '' -t args < "$cmdline"; } 2>/dev/null; then
        continue
    fi
    [[ "${args[0]:-}" == stripe || "${args[0]:-}" == */stripe ]] || continue
    for arg in "${args[@]:1}"; do
        if [[ "$arg" == listen ]]; then
            listeners=$((listeners + 1))
            break
        fi
    done
done
printf 'Stripe CLI listener processes: %s\n' "$listeners"

docker compose exec -T api python -c '
import os
configured = os.getenv("STRIPE_WEBHOOK_SECRET", "").startswith("whsec_")
print("Receiver signing secret configured: " + ("yes" if configured else "no"))
' </dev/null

printf '%s\n' 'Webhook responses (last 30 days, up to 2,000 log lines):'
if ! docker compose logs --no-color --since 720h --tail 2000 api 2>/dev/null |
    sed -nE 's/.*"POST \/webhook HTTP\/[0-9.]+" ([1-5][0-9]{2})( |$).*/\1/p' |
    awk '{count[$1]++} END {for (code in count) print code, count[code]; if (!NR) print "No matching access log entries"}' |
    sort; then
    echo 'Unable to read receiver access logs' >&2
    exit 1
fi

docker compose exec -T db psql -X -U reliability -d reliability -v ON_ERROR_STOP=1 -P pager=off <<'SQL'
BEGIN READ ONLY;
SELECT event_type, count(*) AS events, max(received_at) AS latest_receipt
FROM public.payment_events GROUP BY event_type ORDER BY event_type;
SELECT count(*) AS insufficient_funds_events, max(received_at) AS latest_receipt
FROM public.payment_events
WHERE event_type = 'payment_intent.payment_failed' AND decline_code = 'insufficient_funds';
SELECT count(*) AS deliveries, max(received_at) AS latest_delivery FROM public.webhook_deliveries;
SELECT count(*) FILTER (WHERE dispatched_at IS NULL AND dead_lettered_at IS NULL) AS pending,
       count(*) FILTER (WHERE dispatched_at IS NOT NULL) AS dispatched,
       count(*) FILTER (WHERE dead_lettered_at IS NOT NULL) AS dead_letters,
       COALESCE(sum(attempts), 0) AS attempts,
       max(dispatched_at) AS latest_dispatch
FROM public.outbox;
SELECT count(*) AS reports, max(created_at) AS latest_report FROM public.incident_reports;
ROLLBACK;
SQL
