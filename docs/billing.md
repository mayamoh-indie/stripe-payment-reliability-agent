# Stripe Billing reliability (existing Billing Meters integration scenario)

Stripe now recommends Metronome for most new usage-billing integrations: https://docs.stripe.com/billing/subscriptions/usage-based/recording-usage . This lab deliberately models an existing Billing Meters customer and migration readiness, not a recommendation to build a new metering platform. Compare solutions during discovery.

Use a dedicated sandbox. Manually provision a fictitious customer, one SUM meter per dimension and pricing version, default customer/value payload keys, and compatible CAD per-unit recurring prices. Associate the mapped prices with a sandbox subscription covering the UTC calendar month. No proration, discounts, taxes, credits or test clock support in this slice. The local rating is not Stripe's invoice rounding contract. API calls pin 2026-10-28.endive; verify account support. Never use live mode or real customer data.

Meter identifiers are only protected by Stripe for a limited window (at least 24h), with event timestamps limited to 35 calendar days past/5 minutes future. We conservatively limit submission to 34 days, persist a unique per-usage/dimension claim before sending, and never automatically replay a claimed event. A timeout, crash or malformed acknowledgement is uncertain, requiring operator investigation. Accepted means API acknowledged, not aggregated or invoiced. No automated corrections, sends or live payments.

References: https://docs.stripe.com/api/billing/meter-event/create ; https://docs.stripe.com/api/billing/meter-event-summary/list ; https://docs.stripe.com/api/invoice-line-item/object ; https://docs.stripe.com/api/subscriptions/retrieve .

## Operator commands
Apply the additive schema before use. Set separate restricted sandbox keys STRIPE_BILLING_WRITE_KEY (meter event write only) and STRIPE_BILLING_READ_KEY (subscription, invoice and meter summaries read). The locally supplied mapping must be independently checked in the sandbox dashboard before submission. Only one dimension is submitted per command; repeat with the other configured meter/price. Use a recent synthetic usage ID. Dry-run by default (send without --execute-sandbox exits before network).

```sh
python -m app.billing send --account acct_demo_standard --version 2026-01 --dimension input --customer cus_REPLACE --meter mtr_REPLACE --event-name lab_input --price price_REPLACE --usage-id usage_REPLACE --execute-sandbox
python -m app.billing reconcile --account acct_demo_standard --version 2026-01 --dimension input --customer cus_REPLACE --meter mtr_REPLACE --event-name lab_input --price price_REPLACE --month 2026-11 --subscription sub_REPLACE --invoice in_REPLACE
```

Only attest local completeness with --complete after source reconciliation. The read-only path compares one mapped usage line, not the entire invoice total; incomplete pagination, missing summary, draft invoices, discounts, credits and unsupported proration are blocked. Provider periods must match the expected calendar boundaries exactly. Subscription state is current evidence, not a historical lifecycle audit. Mapping validation in the dashboard, actual calls, subscription provisioning, cycle changes, failed invoice recovery, and n8n integration are pending. Never clear a delivery row to force a retry.
