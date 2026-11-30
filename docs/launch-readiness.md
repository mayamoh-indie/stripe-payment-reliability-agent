# UAT and sandbox launch-readiness assessment

Fictional AI SaaS engagement only. No actual launch is authorized by this utility. A structured manifest records evidence and role-specific attestations for one candidate commit. Default outcome is NO_GO. Even a fully populated, internally consistent bundle returns READY_FOR_HUMAN_REVIEW, never automatic approval. Hashes detect changes to local bytes, not authenticity, actual test success or reviewer identity. Humans must inspect original evidence, actual main SHA, current time, independence and approvals separately. The assessment uses the explicit as-of timestamp for reproducibility; rerun at the actual decision time to avoid stale evidence.

## Rehearse
```sh
python -m app.readiness examples/readiness/pending.json examples/readiness
```
Exit 2 means NO_GO, 0 means ready for human review, 1 means invalid input. CI uses --expect-no-go only to assert that an incomplete example is correctly blocked. The example has no real evidence or approvals.

## Evidence contract
Copy the pending manifest to a private working directory and set candidate_sha to the exact deployed commit, as_of to current UTC. For each gate, place a redacted JSON artifact named <gate>.json in the evidence directory. Record candidate_sha, provenance, status (passed only when verified), observed_at (UTC), artifact_sha256 (SHA-256 of exact bytes). Only the migration rehearsal may use synthetic_ci; security and hypercare require manual_review; all other gates require sandbox_observed. The checker does not parse or authenticate artifacts. Evidence older than seven days or future-dated is blocked. Never store secrets, personal or financial identifiers, or raw provider payloads.

After evidence review, use the printed evidence_digest to bind five separate role approvals (technical, finance, security, operations, sponsor). Each has candidate_sha, evidence_digest, decision ("approve"), reviewer (synthetic reviewer_ identifier), approved_at (UTC, after all evidence). Distinct claimed reviewers are required. Never fabricate signatures or evidence; real approvals must be authenticated outside this lab. Any evidence change invalidates existing approval scope. No GO or write operation exists.

## UAT acceptance matrix
| Gate / owner | Expected evidence |
|---|---|
| migration_rehearsal / data owner | CI artifact, zero exceptions and control deltas |
| destination_preflight / technical lead | verified mappings, collision check, compatible sandbox settings |
| card_success_decline / QA | signed events, success and decline diagnostics |
| acss_lifecycle / QA | hosted mandate and observed asynchronous test lifecycle; eligibility blocker if unavailable |
| billing_reconciliation / finance | sandbox subscription, posted meter quantities and invoice line control totals |
| retry_recovery / engineering | duplicate, outage, recovery and uncertain delivery evidence |
| security_review / security | reviewed findings, restricted keys, logs, access and secrets |
| rollback_rehearsal / release | actual isolated stop/restore and post-restore checks |
| hypercare_handoff / operations | owners, runbooks, escalation channels and thresholds |

This matrix intentionally fails closed if ACSS is unavailable. A different customer scope would require reviewed policy changes, not bypass flags. Issuing is an independent expansion, not in the fictional AI SaaS launch gate.

## Cutover runbook (sandbox rehearsal only)
- T-2 days: freeze source mapping and exports; verify source totals independently; check exact candidate and approved change window.
- T-1 day: rehearse destination collision checks, backup/restore in isolated lab, verify UAT artifacts and remaining blockers.
- T0: human decision after inspecting readiness report. Stop if any unresolved discrepancy, security issue, missing approval or uncertain delivery. Never start live services from this runbook.
- Sandbox cutover: pause only lab workers, verify backup and version, deploy approved candidate, check health/schema, run sandbox smoke tests, reconcile counts and amounts. Resume only lab dispatch after approval.
- Rollback triggers: failed health/signature checks, lost events, unresolved financial mismatch, secret disclosure or failed reconciliation. Stop lab dispatch, preserve durable ledger and external delivery state, investigate; restore only isolated test data using verified procedure. Never replay ambiguous financial sends or restore over live records.
- Record actual timestamps, owner, status, evidence and decision at each step.

## Hypercare (illustrative 5 business days)
Daily review of backlog/dead letters, uncertain notifications and meter sends, missing evidence, payment/billing discrepancies. Proposed lab targets: no unresolved financial discrepancies, no unreviewed uncertain delivery, service health checked before each demo. These are not Stripe SLAs. Critical financial or security anomalies halt further lab activity. Technical and finance owners reconcile before closure. Exit requires documented disposition, runbooks, ownership, and human acceptance; no automatic incident closure.
