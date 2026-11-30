# AI SaaS usage metering

This fictional API business has two fixed synthetic customer plans. Meter input and output tokens separately, in CAD cents per million tokens. Standard v2026-01: 200/800; Pro: 150/600. Effective 2026-12-01 UTC rates become 250/900 and 180/700. These are local illustrative prices, not model-provider or Stripe prices. Pricing versions are append-only by engineering convention; never edit historical schedules. The event stores the applied version/rates. Plan migration, subscriptions, taxes, credits, free tiers, provider delivery and invoice finalization are future work.

Apply the existing additive schema, then from a trusted local shell with DATABASE_URL configured:
```sh
python -m app.usage ingest examples/usage/request.json
python -m app.usage ingest examples/usage/request.json
python -m app.usage report acct_demo_standard 2026-11
```
The first ingest should be accepted and the second duplicate. Same ID with altered evidence fails without changing the ledger. The example represents 1M input and 500k output tokens, a local usage-only subtotal of 600 CAD cents. No AI API or Stripe API is called. New usage IDs represent new billable requests; upstream must assign one stable ID per completed billable request, not per HTTP retry. There is no arbitrary customer identity or prompt content in the event.

UTC calendar-month window is half-open; reports use receipt cutoff and 24-hour close grace. Event time selects price version independently of arrival time. Late events remain recorded and are flagged for review; do not charge a late event automatically. Use --complete only after independently reconciling upstream records; an attestation is not proof. Empty evidence is not a confirmed zero invoice. Round half up once per aggregated dimension/version; never round each request. No floating-point currency arithmetic. The total is a local estimate, not Stripe's invoice rounding guarantee.

The next milestone maps these synthetic accounts and dimensions to Stripe sandbox customers and billing meters, persists delivery state, compares observed quantities/invoice lines and handles asynchronous aggregation. Review https://docs.stripe.com/billing/subscriptions/usage-based/recording-usage before building that adapter.

Application writes are insert-only with unique ID conflict checks. Current local DB owner can still alter tables directly; production privileges, authenticated source ingestion, retention, append-only database grants, upstream completeness and actual Stripe validation remain outstanding.
