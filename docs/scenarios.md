# Scenario execution

- S01: real sandbox card success, simulator success.
- S02: real sandbox insufficient funds, simulator decline.
- S03: local signed duplicate webhook fixture, existing CI test.
- S04: local mock n8n 503 followed by acknowledgement, dispatch CI test.
- S05: ACSS hosted Checkout simulator implemented; verify sandbox capability, mandate and actual processing/terminal events manually.
- S06: stable idempotency key unit test; actual lost-response injection and sandbox verification pending.

Use a fresh run ID for a new scenario. Reuse exactly the same run ID and scenario for a retry within Stripe's idempotency retention window. No secrets or full Stripe payloads in evidence reports. Record sanitized event IDs and actual observations, not expected outcomes as results.

References: https://docs.stripe.com/testing and https://docs.stripe.com/api/idempotent_requests
