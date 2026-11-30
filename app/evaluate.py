"""Offline regression evaluation of deterministic diagnosis, not an LLM benchmark."""

import json
from pathlib import Path

from app.investigate import diagnose


def evaluate(cases):
    outcomes = []
    for case in cases:
        eid = "evt_eval_" + case["id"]
        evidence = {
            "event": {
                "event_id": eid,
                "payment_id": "pi_eval",
                "event_type": case["kind"],
                "status": case["observed"],
            },
            "history": [],
            "deliveries": 2,
        }
        result = diagnose(evidence, case["current"])
        expected_refs = ["event:" + eid] + (
            ["stripe:current_payment_state"] if case["current"] is not None else []
        )
        correct = (
            result["classification"] == case["expected"]
            and result["escalation_required"] == case["escalate"]
            and result["evidence_refs"] == expected_refs
            and result["duplicate_deliveries_observed"] == 1
            and (not result["root_cause_established"] or case["expected"] == "customer_decline")
        )
        outcomes.append(
            {
                "id": case["id"],
                "expected": case["expected"],
                "actual": result["classification"],
                "passed": correct,
            }
        )
    return {
        "evaluation_type": "synthetic deterministic regression",
        "total": len(outcomes),
        "passed": sum(x["passed"] for x in outcomes),
        "results": outcomes,
        "limitations": "Hand-authored cases, not a held-out dataset or empirical AI accuracy.",
    }


def main():
    path = Path(__file__).resolve().parents[1] / "evaluations" / "cases.json"
    result = evaluate(json.loads(path.read_text()))
    print(json.dumps(result, indent=2))
    return int(not result["total"] or result["passed"] != result["total"])


if __name__ == "__main__":
    raise SystemExit(main())
