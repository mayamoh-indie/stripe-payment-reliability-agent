# Investigation agent

The agent retrieves a bounded (20 row) payment event history and duplicate delivery count from PostgreSQL using parameterized SELECT statements in a read-only transaction; it optionally retrieves current payment state from Stripe using a restricted test key. Only normalized fields are exposed. A deterministic decision table handles asynchronous pending, recovered payments, current-vs-observed state mismatch, customer decline, success and insufficient evidence. Historical events alone are not authoritative and the agent abstains when Stripe state is unavailable.

## Configuration
Create a restricted sandbox API key granting PaymentIntents read access, no write access. Configure STRIPE_DIAGNOSTIC_KEY locally, never in GitLab source. Use a distinct random AGENT_API_TOKEN. For production-inspired isolation configure AGENT_DATABASE_URL with a separate SELECT-only database login (grant SELECT on payment_events, webhook_deliveries and merchant_orders only); the compose profile defaults to the lab database owner, protected by read-only transaction but not a true least-privilege role. Do not use that default beyond local testing.

```sh
docker compose --profile agent up --build -d
# From host, substitute event ID and your local token through an environment variable.
curl -H "Authorization: Bearer $AGENT_API_TOKEN" http://127.0.0.1:8001/internal/investigate/evt_REPLACE
```

n8n can call this endpoint from a trusted private network using its HTTP Request node with Header Auth. The API is bound to loopback by default; container-to-container connectivity requires joining a trusted shared Docker network or explicitly configuring an appropriately protected private endpoint. Never expose it publicly. WF-02 import and execution verified; see [manual investigation guide](../n8n/README.md).

## Optional AI review
The service endpoint is deterministic, never calls a paid model. For explicit interactive testing, configure ENABLE_AI_REVIEW=1, OPENAI_API_KEY and OPENAI_MODEL in a secure local environment and run python -m app.investigate evt_REPLACE --ai-review with a DATABASE_URL reachable from that execution environment. One bounded model call can recommend escalation but cannot change the diagnosis or remove mandatory escalation. Only sanitized categorical facts are sent, no payment IDs or raw metadata. This is an advisory model review, not an autonomous multi-tool LLM. Global spend quotas and empirical model evaluations are not yet implemented; keep disabled by default. No automatic model spend. Two actual explicit reviews using requested gpt-6-luna returned agree. The mismatch escalation remained true. The model does not receive reconciliation amounts or order details. Invalid-key fallback and named configuration checks passed. See the guide for temporary stdin credential injection.

References:
- https://docs.stripe.com/api/payment_intents/retrieve
- https://platform.openai.com/docs/api-reference/responses/create

## Limitations
Synthetic merchant order reconciliation is available; no production order integration; state mismatch is a symptom, not proof of missing webhooks. Duplicate delivery is not proof of duplicate charges. History is truncated to 20 events. Core sandbox, WF-01, WF-02 and explicit model review observed; remaining product and production validation pending.
