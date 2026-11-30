# Automated incident operations

WF-01 now validates the event envelope, calls the internal operations endpoint and replies only after the report and enabled notification jobs are committed. The worker retains at-least-once delivery. Report IDs and channel jobs are unique per Stripe event ID. Repeated intake returns the original result; reports are immutable event snapshots, not refreshed incident state. WF-02 remains a fresh read-only investigation for operators.

## Deploy
Apply schema changes first:
```sh
docker compose up --build -d db api
docker compose exec api python -c 'from app.main import initialize; initialize()'
docker compose --profile ops --profile agent up --build -d
```
Set OPS_API_TOKEN and STRIPE_DIAGNOSTIC_KEY locally before this step. Configure independent OPS_DATABASE_URL with SELECT on payment_events, webhook_deliveries and merchant_orders, SELECT/INSERT on incident_reports and notification_jobs. Default owner login is local lab only. The operations service binds loopback; join a trusted private Docker network or configure an authenticated private endpoint for existing n8n. Configure the WF-01 Header Auth credential and the separate operations HTTP Request Header Auth credential. Change its internal URL as needed; activate only after testing.

Start the dispatcher only after confirming WF-01 is reachable. Deploy optional notifications only after explicitly configuring channel credentials and flags. Set ENABLE_DISCORD=1 and a dedicated private Discord webhook; set ENABLE_GITLAB=1, numeric target project ID and a scoped GitLab token with issue creation permissions. The same flags must be set when the operations service creates the incident. All flags default to disabled. Keep tokens and URLs out of repository files and logs.

```sh
docker compose --profile dispatch --profile ops up --build -d
# Optional, only after configuration:
docker compose --profile notify up --build -d notifier
```

No external issue or notification has been sent during implementation. Notifications include only sandbox event ID, fixed classifications and runbook reference. GitLab issues are confidential. Discord mentions disabled. Notification delivery is not exactly once: jobs are atomically claimed before sending; timeout, crash or ambiguous response leaves uncertain/sending state and requires operator inspection. Never automatically reset these rows. Check remote destination for the event ID before any deliberate retry. There is no automated cross-event aggregation yet. Reports that predate enabled channels are not automatically backfilled. No public inbound access needed.

Review reports and queue using sql/operations.sql. Actual n8n execution, destination delivery and Docker deployment remain unverified. Automatic AI calls remain disabled.
