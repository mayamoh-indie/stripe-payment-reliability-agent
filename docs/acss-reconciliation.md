# ACSS / merchant reconciliation demonstration

Stripe Canadian PAD requires bank verification and mandate collection, with delayed payment confirmation. Use hosted sandbox Checkout to collect these; do not use a real bank account or identity. See https://docs.stripe.com/payments/acss-debit and https://docs.stripe.com/payments/acss-debit/accept-a-payment . A Canadian or US account must be eligible; enable the payment method in the selected sandbox. Exact hosted configuration and test account behavior still require a real sandbox run.

1. Keep the sandbox CLI listener active. Set STRIPE_SANDBOX_KEY locally (test key only).
2. Run python -m app.acss --payment-method-configuration pmc_YOUR_SANDBOX_CONFIGURATION --run-id pad001 --execute-sandbox from a local venv. Open the returned Checkout URL privately, not in public logs.
3. Follow Stripe's official test bank details for the hosted flow, including mandate confirmation and any test verification steps. Observe the dashboard and webhook transitions; do not assume processing equals success. Do not use real bank details.
4. Identify the PaymentIntent ID from the sandbox Dashboard. Register a synthetic CAD 10 order via `docker compose exec api python -m app.orders --order-id ord_pad001 --payment-id pi_REPLACE --amount 1000 --currency cad --status pending --synthetic-order`. This applies the additive schema for existing volumes; alternatively run `docker compose exec api python -c 'from app.main import initialize; initialize()'` before starting the agent profile.
5. Query a stored event through the investigation API. Compare the order status, current Stripe status, amount, currency and received amount.
6. Capture sanitized results for processing, success, failure and delayed transitions when observed. A test session created successfully is not proof a payment completed.

For card reconciliation use the same order registration command, substituting the actual sandbox PaymentIntent ID. Orders are explicit synthetic records; they are not auto-fulfilled or mutated by the agent. This lab models one order per payment and fixed full payment; partial capture, refunds, disputes, multi-payment orders and FX conversions are not covered. A succeeded PAD can still be disputed or fail later; no unconditional fulfillment recommendation is made.

## SQL and evidence
See sql/reconciliation.sql. The latest view is by event creation timestamp and may be stale or ambiguous; use the agent's current Stripe GET as authoritative for the retrieved PaymentIntent, not the latest webhook alone. Reports without a registered order explicitly say so. Configure a separate SELECT-only agent database login and grant it SELECT on merchant_orders in addition to payment_events and webhook_deliveries. Apply schema changes using the database owner, never the diagnostic credential.

## API compatibility update
Use an ACSS-only payment method configuration created in the sandbox Payment methods settings. Supply its `pmc_` ID via `--payment-method-configuration`. Requests explicitly use API version `2026-09-30.endive`; the deprecated `payment_method_types` request field is removed. The returned payment method list must be exactly ACSS debit or the tool refuses to provide a checkout URL. An unused sandbox Session may already exist on failure; do not treat a returned error as proof of no provider object. Eligibility and actual lifecycle require sandbox verification. See https://support.stripe.com/questions/fix-the-payment-method-types-error.
