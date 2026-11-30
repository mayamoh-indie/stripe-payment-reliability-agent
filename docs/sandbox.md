# Sandbox setup

The examples in the repository README run without Stripe credentials. For a provider-backed test, sign in to an isolated sandbox and verify its test-mode identity using `stripe whoami`.

1. Create an owner-only `.env` from `.env.example`. Configure the CLI sandbox signing secret, a random database password and separate bearer tokens privately. Never commit them.
2. Run `bash scripts/listen-sandbox.sh` in a private terminal, or in a dedicated tmux session over SSH. Keep the signing secret out of screenshots and logs.
3. Run `bash scripts/preflight.sh` then `bash scripts/deploy-local.sh` in an isolated lab. Verify health and schema with `bash scripts/check-local.sh`. See [n8n setup](../n8n/README.md) for dispatch.
4. Run `bash scripts/check-webhook-sandbox.sh` before and after the test. Confirm the listener and receiver use the same signing secret. Report the match status without exposing the values.
5. Run an authorized [sandbox scenario](scenarios.md). Verify receipt, dispatch acknowledgement and incident persistence. Keep provider identifiers out of shared evidence.

Use loopback bindings, preserve database volumes, and keep optional notification and model review flags disabled during core testing.
