# Integrated operations dashboard

Read-only local lab at 127.0.0.1:8003. No Stripe or AI calls, financial mutations, incident closure or automatic deployment actions. All data can contain synthetic fixtures. Activity counts use receipt time, not occurrence cohorts; failure events are not unique failed payments or a failure rate. Outstanding counts include all ages; escalation reports are historical snapshots, not confirmed open incidents. Unlinked observations do not establish errors. No data is not healthy. Accepted meter claims are not invoiced charges.

## Setup

Apply additive schema updates with the existing deployment procedure. Provision a separate PostgreSQL login interactively, with a distinct password and SELECT-only grants. Connect as the lab database owner using `docker compose exec db psql -U reliability -d reliability`, then in psql:

```sql
CREATE ROLE dashboard_reader LOGIN;
\password dashboard_reader
GRANT CONNECT ON DATABASE reliability TO dashboard_reader;
GRANT USAGE ON SCHEMA public TO dashboard_reader;
GRANT SELECT ON payment_events, issuing_events, usage_events, outbox,
    incident_reports, notification_jobs, billing_deliveries TO dashboard_reader;
ALTER ROLE dashboard_reader SET default_transaction_read_only = on;
```

The database ROLE default is defense in depth; the API also opens a repeatable-read read-only transaction with a statement timeout. Verify effective privileges and existing PUBLIC grants; do not use a privileged or production account. Configure DASHBOARD_DATABASE_URL in the private .env (host=db dbname=reliability user=dashboard_reader password=...); use a strong distinct DASHBOARD_TOKEN. Do not commit either. Set DASHBOARD_CANDIDATE_SHA to the actual deployed SHA, not an arbitrary example. Create the ignored dashboard-evidence directory and make read-only artifacts readable by container UID 10001. Do not store credentials in that directory.

```sh
mkdir -p dashboard-evidence
docker compose --profile dashboard up -d --build dashboard
```

Open http://127.0.0.1:8003 and authenticate as dashboard with the configured token as password. For remote access use an SSH local port forward or a protected TLS gateway; Basic authentication is not encrypted by HTTP. Never expose this service publicly. No token in URL, logs or browser JavaScript; no client scripts. Stop with docker compose --profile dashboard stop dashboard.

## Optional evidence

Copy redacted operator-produced reports into dashboard-evidence; not automatically fetched or generated. Fixed filenames partner.json (app.issuing_reconcile), anomalies.json (app.issuing_anomalies), billing.json (app.billing reconcile), migration-rehearsal.json (CI artifact). The first three are labeled unverified operator reports, rejected if their embedded timestamp is future or older than 24 hours; the migration artifact is synthetic and has no authenticated freshness. Only aggregate counts/status appear. For launch readiness, copy a private manifest.json and corresponding gate artifacts as documented in launch-readiness.md; dashboard reassesses at current UTC time against configured candidate SHA. Missing or invalid evidence stays unavailable/NO_GO. Local files and attestation identities are not authenticated. No hidden background jobs.

JSON endpoint /api/summary uses the same authentication and snapshot. This is a single-host demonstration, not monitoring at Stripe scale. Real deployment, browser/TLS validation, production-grade identity, DB least-privilege verification and sandbox evidence remain pending.
