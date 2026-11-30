#!/usr/bin/env bash
# Run interactively with an already authorized dedicated sandbox CLI profile.
# No caller-supplied flags, no live-mode option, no daemon installation.
set -euo pipefail
command -v stripe >/dev/null || { echo "Install the official Stripe CLI first"; exit 1; }
exec stripe listen --events "payment_intent.created,payment_intent.succeeded,payment_intent.payment_failed,payment_intent.processing,payment_intent.canceled,payment_intent.requires_action,payment_intent.amount_capturable_updated,issuing_authorization.created,issuing_authorization.updated,issuing_transaction.created,issuing_transaction.updated" \
    --forward-to http://127.0.0.1:8000/webhook
