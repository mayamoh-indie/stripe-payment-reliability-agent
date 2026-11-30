# Partner reconciliation starting slice

Offline, synthetic only. Run from the repository root:

```sh
python -m app.partner_reconcile examples/partner/internal.csv examples/partner/partner.csv
```

The sample intentionally produces exit 2 (discrepancy review required): two matching IDs, four discrepancy IDs. Exit 0 indicates no discrepancies in the supplied complete fixtures. Input validation errors are reported without dumping raw input. CI checks the expected outcomes.

Both files are assumed to be normalized for the same reporting window and mapped to a shared synthetic transaction identifier. Amounts are integer minor units, positive captures and negative refunds under the lab convention. Actual Stripe/partner sign conventions may differ and must be mapped at the adapter. Raw duplicate rows are included in separate per-currency raw control totals and flagged, never silently discarded. No cross-currency totals, no loss estimates, no automatic corrective transaction.

Next: add a separate Issuing adapter, real sandbox test helpers if eligible, explicit feed completeness/window controls, authorization-to-many-captures handling, independent refund links, SQL trend/anomaly tracking and partner-facing briefs. The current slice is not actual Issuing integration or real partner data.
