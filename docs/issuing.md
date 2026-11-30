# Issuing reliability — observational sandbox slice

Stripe Issuing is distinct from merchant acceptance. The existing signed webhook receiver now accepts v1 snapshot issuing_authorization.created/updated and issuing_transaction.created/updated; it stores minimized snapshots and delivery counts in separate PostgreSQL tables. Do not configure this lab as a synchronous authorization decision endpoint. issuing_authorization.request is rejected; no approval, decline, card creation or mutation API is present.

## Manual sandbox validation
Access depends on account and country eligibility. If Issuing is enabled in your sandbox, use the official Dashboard test purchase and capture flows at https://docs.stripe.com/issuing/testing . Create only test cards using fictitious details. Configure the CLI listener to forward the four observational event types along with existing payment types. Run an approved authorization, multiple partial captures, a refund, a reversal/decline and a force capture if available. Never configure a live endpoint or paste cardholder data, PAN, CVC, raw event payloads or credentials into logs.

Apply schema changes via the existing deployment procedure. Retrieve observed local evidence with the existing INTERNAL_API_TOKEN:
```sh
curl -H "Authorization: Bearer $INTERNAL_API_TOKEN" http://127.0.0.1:8000/internal/issuing/iauth_REPLACE
```
The report counts unique transaction IDs, not event snapshots. It preserves Stripe's original signed amount in integer minor units, separates captures/refunds and currency, and excludes authorization holds from totals. Multiple captures may exceed or fall below the original authorization; that alone is not proof of an incident. Equal-timestamp inconsistent snapshots are excluded and flagged. Unlinked transactions and truncated histories require review. No statement of settlement correctness or loss is made. For an unlinked transaction use ipi_REPLACE.

The optional Python read helper app.issuing.retrieve accepts a restricted test key with Issuing Authorizations/Transactions read permissions. It performs GET only and validates returned identity and livemode, with no expansion of sensitive objects. It is not automatically invoked by the local endpoint. Do not enable a write key on the diagnostic service.

## Boundaries
No real Issuing execution yet; CI uses signed fixtures, real local PostgreSQL and mocked reads. This slice supports one sandbox account, not Connect account scoping or v2 thin events. It does not persist card/cardholder IDs, names, PAN, CVC, merchant names or raw metadata. Issuing evidence is not yet dispatched through the payment outbox or AI/n8n incident chain; partner reconciliation adapter, provider-current comparison, anomaly thresholds and operator incident briefs are next. Existing synthetic partner CSV convention is positive captures/negative refunds, not Stripe signs; an explicit mapping must precede comparison.

Sources: https://docs.stripe.com/issuing/testing ; https://docs.stripe.com/api/issuing/authorizations ; https://docs.stripe.com/api/issuing/transactions ; https://docs.stripe.com/api/events/types .
