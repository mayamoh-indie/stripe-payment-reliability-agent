# Illustrative AI SaaS implementation delivery pack

Fictional engagement, not an actual customer. See [discovery](ai-saas-launch.md), [migration rehearsal](../migration.md), [usage rating](../usage-metering.md) and [Billing](../billing.md).

## Scope and success criteria
Launch card acceptance, eligible ACSS, and legacy usage-billing reliability in a Stripe sandbox. Keep Issuing an independent expansion. Source-to-stage counts, token quantities and CAD usage subtotals reconcile exactly; no unresolved exceptions. Payment/billing sandbox UAT and operations handoff are separate gates. Outside scope: live processing, real data, tax determination, payment method transfer, historical invoice recreation, multi-country launch, guaranteed Metronome conversion.

## Stakeholder responsibilities (illustrative)
| Work | Responsible | Accountable | Consulted |
|---|---|---|---|
| Discovery and scope | Consultant | Customer sponsor | Product, finance |
| API integration and security | Customer engineer | Customer technical lead | Consultant, security |
| Export and mapping | Data engineer | Data owner | Finance, consultant |
| Reconciliation | Finance analyst | Finance lead | Data engineer |
| UAT | QA lead | Product owner | Finance, support |
| Launch decision | Release lead | Customer sponsor | Security, finance, operations |
| Hypercare | Support engineer | Operations lead | Consultant, engineering |

## Decisions and dependencies
| Decision | Proposed / status | Evidence needed |
|---|---|---|
| Billing product selection | Existing Billing Meters compatibility; assess Metronome for new deployment | Requirements and product fit; customer approval pending |
| Usage ID strategy | Stable single-source ID mapped to deterministic local ID | Source ownership and replay test |
| Pricing | Event-time version, CAD only | Approved pricing agreement and rate fixtures |
| Migration method | Offline dry-run first | Export manifest, mapping and independent controls |
| Activation | Manual go/no-go | Sandbox UAT, finance sign-off, rollback rehearsal |

## Illustrative status update
Scope and technical artifacts in development. Dry-run tool and fixture are available; CI evidence must be checked for the merged SHA. Launch status: NOT READY. Pending real sandbox validation, destination preflight, independent control totals, stakeholder acceptance, approved rollback and operational handoff. There are no genuine customer stakeholders or approvals.

## Risk and escalation
| Risk | Mitigation | Owner |
|---|---|---|
| Duplicate or conflicting source events | Quarantine both, verify source ID, rerun | Data owner |
| Incorrect plan or amount | Explicit mapping and zero-delta controls | Finance |
| Late events | Freeze reporting cutoff, review post-cutoff adjustments | Finance |
| Incompatible provider configuration | Verify sandbox product and pricing mapping | Technical lead |
| Unsupported migration of sensitive payment data | Use provider-approved process; exclude from export | Security |
| Missing launch approval | Explicit no-go until verified | Sponsor |
