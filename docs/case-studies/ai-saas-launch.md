# Illustrative customer engagement: AI SaaS launch

Fictional scenario, not an actual client or Stripe engagement.

A Canadian AI API startup wants to launch paid access, combining recurring subscription fees and usage-based charges for tokens. It wants to accept cards and eligible local payment methods, operate international billing over time and reconcile its account credits and invoices. It also wants an expense-card program; treat Issuing as an independent expansion, subject to eligibility.

## Discovery
Confirm billable units (input/output, rounding, free allowance, retries), pricing version, source of usage truth, region/currency, tax responsibility, identity mapping, historic balances, existing contracts, support ownership and accounting reconciliation requirements. Open questions must remain open until verified. No tax advice or eligibility assumptions.

## Proposed phases
| Phase | Illustrative owner | Exit criteria |
|---|---|---|
| Discovery | Consultant + customer product/finance | approved scope, metrics, dependencies |
| Integration design | Integration engineer + customer backend | reviewed ADRs, credentials and sandbox plan |
| Migration rehearsal | customer data owner + engineer | input counts, duplicates and control totals reconciled; no real writes |
| UAT | customer QA + finance | card and billing workflows, failure cases, invoice accuracy |
| Cutover | customer release owner | signed go/no-go, backup and rollback reviewed |
| Hypercare | support + engineering | incident dashboard, escalation owner, handoff approved |

## Illustrative risk register
- Meter double count: unique source event IDs and replay test.
- Async lag: wait for aggregation/terminal state and reconcile.
- Invalid mapping: reject and quarantine rows in dry run.
- Country/currency mismatch: validate product eligibility before rollout.
- Unverified AI advice: references, bounded actions and human review.
- Missing stakeholder approval: no go; mock executive status must explicitly report remaining blockers.

Actual acceptance evidence remains pending. This case is a template to evolve into a runnable demo; no real stakeholders, revenue or implementation success are claimed.
