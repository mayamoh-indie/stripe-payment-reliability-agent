# Stripe Payment Reliability Agent

Independent sandbox lab for diagnosing payment integration incidents and tracing signed webhooks through PostgreSQL, an outbox worker, and n8n.

## Verified sandbox incident

A Stripe CLI listener had stopped. The receiver's signing secret also differed from the active CLI session. I investigated the listener, receiver logs, database ledger and outbox over SSH, aligned the secret, and recreated only the receiver from its existing image. One subsequent sandbox insufficient-funds fixture produced these observations.

| Check | Result |
| --- | --- |
| Webhook receipts | Two HTTP 200 responses |
| PostgreSQL | Two distinct events and two delivery records |
| Dispatch and investigation | Two acknowledged dispatches and two persisted reports |
| Decline diagnosis | `customer_decline`, runbook `RB-03`, no escalation |
| Outbox and notifications | Zero dead letters or notification jobs for the payment |

Earlier sandbox tests covered card success, controlled duplicate replay, downstream outage recovery, and a USD 5 order mismatch. ACSS, Issuing and Billing paths are implemented with deterministic tests. Provider-backed lifecycle validation is pending for those paths.

## Architecture

```mermaid
flowchart LR
  S[Stripe sandbox and CLI] --> A[FastAPI webhook receiver]
  A --> P[(PostgreSQL event and delivery ledger)]
  A --> O[(Transactional outbox)]
  O --> N[n8n intake]
  N --> I[Operations API and investigation]
  I --> R[(Incident report)]
```

The receiver validates signatures and timestamps and commits the event, delivery, and outbox together before acknowledgement. Redelivery adds an audit record while the event ID prevents duplicate outbox work. Dispatch is at-least-once with bounded retries and dead-letter evidence. The investigation can use restricted read-only Stripe access and explicit advisory model review.

## Run the credential-free examples

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m app.evaluate
python -m app.migration examples/migration/customers.csv examples/migration/usage.csv examples/migration/manifest.json
python -m app.readiness examples/readiness/pending.json examples/readiness --expect-no-go
```

The source baseline passed 299 tests at 93% statement coverage. CI supplies a disposable PostgreSQL 16 database. Set `DATABASE_URL` and `REQUIRE_DB=1` only against a dedicated test database to run the integration suite yourself.

## Explore the implementation

- [Sandbox setup](docs/sandbox.md) and [failure scenarios](docs/scenarios.md)
- [Diagnosis runbooks](runbooks/payment-diagnosis.md) and [n8n workflow setup](n8n/README.md)
- [Issuing and financial partner reconciliation](docs/partner-operations.md)
- [Implementation delivery case study](docs/case-studies/implementation-delivery.md)
- [AI SaaS usage and Billing case study](docs/case-studies/ai-saas-launch.md)

This is an independent portfolio project. Use synthetic inputs and a dedicated Stripe sandbox.
