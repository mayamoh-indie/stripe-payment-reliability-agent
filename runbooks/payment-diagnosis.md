# Payment diagnosis runbooks

- RB-01: Observed success/recovery. Verify current PaymentIntent, reconcile merchant order using an idempotent fulfillment ledger (not implemented), never assume duplicate events mean duplicate payments.
- RB-02: Processing. Wait for terminal state; inspect method-specific expected timing; do not fulfill prematurely.
- RB-03: Insufficient funds. Verify current decline code, request another payment method, avoid automatic blind retries.
- RB-04: Current state mismatch. Compare timestamps, fetch current state, inspect event delivery and outbox history. Do not infer an outage from event ordering alone.
- RB-05: Insufficient evidence. Record missing evidence, check API credentials and availability, escalate for human review.
