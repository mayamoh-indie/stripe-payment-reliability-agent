# Stripe Payment Reliability Agent

Independent sandbox lab for diagnosing payment integration incidents and tracing signed webhooks through PostgreSQL, an outbox worker, and n8n.

## Project map

| If you want to… | Start here |
| --- | --- |
| Understand the service path and failure handling | [Architecture and delivery flow](#architecture) |
| See what was observed in the Stripe sandbox | [Verified sandbox incident](#verified-sandbox-incident) |
| Run the credential-free examples and tests | [Quick start](#run-the-credential-free-examples) and [tests](#tests) |
| Reproduce delivery and recovery scenarios | [Scenario guide](docs/scenarios.md) and [payment diagnosis runbook](runbooks/payment-diagnosis.md) |
| Configure webhook intake and operations | [Sandbox setup](docs/sandbox.md), [n8n workflow](n8n/README.md), and [operations API](docs/operations.md) |
| Explore payment methods and reconciliation | [ACSS](docs/acss-reconciliation.md), [Issuing](docs/issuing.md), [Billing](docs/billing.md), and [partner operations](docs/partner-operations.md) |
| Review implementation and launch planning | [Migration rehearsal](docs/migration.md), [launch readiness](docs/launch-readiness.md), and the [delivery case study](docs/case-studies/implementation-delivery.md) |
| Explore AI usage controls | [Usage metering](docs/usage-metering.md) and the [AI SaaS launch case study](docs/case-studies/ai-saas-launch.md) |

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

### Webhook and recovery flow

```mermaid
flowchart TD
  S[Stripe sandbox / CLI] --> V[FastAPI verifies signature, timestamp, and sandbox mode]
  V --> Q{Valid and supported event?}
  Q -- no --> X[Reject with HTTP 400; do not persist]
  Q -- yes --> D{PostgreSQL available?}
  D -- no --> Y[Return HTTP 503 so delivery can be retried]
  D -- yes --> T[Transaction records event and delivery]
  T --> N{New event ID?}
  N -- duplicate --> A[Keep delivery audit; do not add another outbox row]
  N -- new --> O[Insert one outbox row]
  O --> W[Worker sends minimal authenticated envelope]
  W --> H[n8n intake]
  H --> I[Operations API persists investigation report]
  I --> R[Worker records acknowledged dispatch]
  W -- timeout or invalid acknowledgement --> B[Bounded backoff and retry]
  B -- attempts remain --> W
  B -- retry limit reached --> L[Dead-letter evidence for manual review]
```

This is an at-least-once workflow. A repeated event ID adds a delivery audit without creating duplicate outbox work. Dead-lettered work is visible for an operator; it is not replayed automatically.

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

## Integration guides

- [Sandbox setup](docs/sandbox.md) and [failure scenarios](docs/scenarios.md)
- [Diagnosis runbooks](runbooks/payment-diagnosis.md), [n8n workflow setup](n8n/README.md), and [operations API](docs/operations.md)
- [ACSS reconciliation](docs/acss-reconciliation.md), [Issuing](docs/issuing.md), [Billing](docs/billing.md), and [partner operations](docs/partner-operations.md)
- [Usage metering](docs/usage-metering.md), [migration rehearsal](docs/migration.md), and [launch readiness](docs/launch-readiness.md)
- [Implementation delivery](docs/case-studies/implementation-delivery.md) and [AI SaaS launch](docs/case-studies/ai-saas-launch.md)

This is an independent portfolio project. Use synthetic inputs and a dedicated Stripe sandbox.
