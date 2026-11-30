# Issuing partner operations

This slice compares a **synthetic** partner feed with minimized observed sandbox webhook evidence. The daily manifest declares the UTC day, completeness and row count. It uses locally mapped Stripe transaction IDs, integer minor units and partner sign convention (positive capture, negative refund). No real partner integration or settlement validation.

## Reproduce

Apply the additive schema using the existing deployment procedure. Supply a fixture with transaction IDs corresponding to the locally observed created-event cohort:
```sh
python -m app.issuing_reconcile examples/partner/issuing-day.json
```
Set DATABASE_URL securely. The example is intentionally not automatically seeded and can report unmatched rows. Exit 2 requires review, not a runtime failure. Only use --internal-complete when you have independently checked the event cohort (e.g. pagination against the sandbox provider and replayed missing deliveries). Partner completeness is an input attestation, never inferred from its row count.

Window is UTC [midnight, next midnight), anchored on issuing_transaction.created webhook timestamps, **not** clearing or settlement date. Latest observed snapshots before the event-time cutoff are selected, with a 24-hour maturity grace and receipt-time cutoff. Late arrivals are counted; rerun with new as-of time to incorporate evidence. Same-timestamp conflicting objects and unsupported signs are quarantined, including their partner rows. If the snapshot bound is exceeded, no partial financial comparison is emitted. Unattested or immature comparisons identify candidates only. Even attested discrepancies need provider/partner confirmation; raw deltas are not lost money.

## Trend investigations

The read-only SQL helper app.issuing_anomalies.observed_daily(conn, day, as_of) returns daily distinct created-object counts for one target and seven preceding UTC days. Pass those rows to assess(day, rows, complete_days, as_of), where complete_days is an explicit set of operator-attested UTC dates. No zero filling absent dates. Volume alert when current <= 50% or >= 200% of seven-day mean, with baseline mean >= 20. Decline rate alert when >=20% and >=10 percentage points above pooled baseline, with >=20 current authorizations and >=140 across baseline; ambiguous approval evidence suppresses this metric. These are illustrative lab thresholds, not Stripe metrics or SLAs. Counts are per-day distinct created objects, not real business traffic. The day must be closed for at least 24 hours and operator-attested before use. Run `python -m app.issuing_anomalies YYYY-MM-DD` with a repeated `--complete-day YYYY-MM-DD` argument for each of the eight independently checked days. Missing or unverified days deliberately suppress evaluation.

## Partner incident handoff (template)
- Window and observed-as-of UTC; partner/source identifier; completeness attestations and blockers.
- Discrepancy IDs/count by type, quarantine IDs, currency-separated control totals, late observation count.
- Impact: currently unknown; do not infer financial loss, settlement correctness or customer impact.
- Owner: integration operations; request partner feed coverage and current provider object verification.
- Next actions: verify mapping and sign, confirm event/settlement date definitions, replay missing evidence, rerun comparison and record final disposition. Escalate unresolved discrepancies to a human.

No automated notification or financial action in this slice. Trend evaluation is a Python/SQL tool, not yet scheduled in n8n. Actual partner data, independent provider completeness and real sandbox validation remain outstanding.
