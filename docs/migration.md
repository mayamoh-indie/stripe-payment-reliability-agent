# Customer migration accelerator

Fictional AI SaaS legacy usage export; offline dry run only. The toolkit stages normalized local usage events, not Stripe customers, subscriptions, payment instruments, balances, or invoices. No external calls, database modifications, or automatic import. The source uses synthetic identifiers and the existing fixed CAD plans.

Run from the checkout:
```sh
python -m app.migration examples/migration/customers.csv examples/migration/usage.csv examples/migration/manifest.json
```
Exit 0 indicates the supplied synthetic source controls agree and the batch is ready for a further rehearsal. Exit 2 means review required (or invalid input). Reject an entire batch for migration if any blocker exists, even though the report contains staged candidates. Never feed blocked staged events to a writer.

## Controls
- CSV schema, row/byte ceilings, synthetic legacy IDs, one-to-one account mapping, plan/currency checks.
- Duplicate usage IDs are quarantined in full (not silently deduplicated), invalid account/time/token/price evidence rejected.
- Stable SHA-256-derived usage IDs allow repeated rehearsals without changing identities. Source legacy usage IDs must be globally stable across repeated exports in this single-source lab; no multi-source namespace support.
- Independently supplied source manifest declares UTC month, cutoff after maturity grace, completeness, source row count and per-account event/token/usage-subtotal control totals. It is an attestation, not proof of authenticity or completeness.
- Rating uses the same versioned pricing and aggregate rounding as the existing local usage ledger. No floating-point calculations. Only CAD; no FX or invoice totals.
- Output includes exact input hashes, row-number exceptions without raw invalid values, deterministic proposed events, counts, totals and deltas. The output is intended only for synthetic data. The example source is intentionally complete and consistent.

## Implementation gates
Discovery: confirm source-of-truth, legacy ID scope, export boundaries, plan mappings, rate effective dates, migration type, tax/credit exclusions and ownership.
Design: approve data contract, reconciliation tolerances (zero for this lab), read-only destination preflight, stable replay IDs.
Rehearsal: export and independently reconcile control totals, freeze evidence hashes, investigate every exception, regenerate and compare.
UAT/cutover: separate approval and deployment gates; do not treat dry-run readiness as launch clearance. See the case study and future launch checklist.

Actual customer/account migration, destination collisions, payment method portability, historical invoices, Stripe/Metronome migration support, cutover and rollback execution remain outstanding. Never transfer PAN or bank details using this toolkit. Existing Billing Meters to Metronome evaluation remains a discovery decision, not implemented migration.
