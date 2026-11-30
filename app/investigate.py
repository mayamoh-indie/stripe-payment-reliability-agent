"""Read-only, bounded investigation with optional explicit model review."""

import argparse
import json
import os
from datetime import datetime, timezone

import httpx

from app.main import connect, identifier, safe_code
from app.orders import compare

STATUSES = {
    "requires_payment_method",
    "requires_confirmation",
    "requires_action",
    "processing",
    "requires_capture",
    "canceled",
    "succeeded",
}
RUNBOOKS = {
    "payment_recovered": (
        "RB-01",
        "Payment now succeeded; reconcile the merchant order. Do not retry.",
    ),
    "lifecycle_progressed": (
        "RB-01",
        "Historical creation event; current payment succeeded. Reconcile before fulfillment.",
    ),
    "pending": ("RB-02", "Await a terminal event and reconcile before fulfillment."),
    "customer_decline": ("RB-03", "Request another payment method; do not blindly retry."),
    "state_mismatch": ("RB-04", "Inspect event ordering and reconcile using current Stripe state."),
    "success": ("RB-01", "Verify merchant order reconciliation; do not repeat fulfillment."),
    "unknown": ("RB-05", "Escalate with the available evidence; root cause is not established."),
}


def history(event_id):
    identifier(event_id, "evt_")
    with connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '3000ms'")
        event = conn.execute(
            """
            SELECT event_id, payment_id, event_type, status, method, decline_code, stripe_created
            FROM payment_events WHERE event_id=%s
        """,
            (event_id,),
        ).fetchone()
        if not event:
            return None
        rows = conn.execute(
            """
            SELECT event_id, event_type, status, stripe_created
            FROM payment_events WHERE payment_id=%s
            ORDER BY stripe_created DESC, event_id DESC LIMIT 20
        """,
            (event["payment_id"],),
        ).fetchall()
        delivery = conn.execute(
            """
            SELECT count(*) AS deliveries FROM webhook_deliveries WHERE event_id=%s
        """,
            (event_id,),
        ).fetchone()
        order = conn.execute(
            "SELECT order_id, payment_id, amount, currency, status FROM merchant_orders WHERE payment_id=%s",
            (event["payment_id"],),
        ).fetchone()
    if delivery is None:
        return None
    return {"event": event, "history": rows, "deliveries": delivery["deliveries"], "order": order}


def retrieve(payment_id, key, client):
    identifier(payment_id, "pi_")
    # Restricted test key is mandatory. Grant PaymentIntents read only.
    if not key or not key.startswith("rk_test_"):
        raise ValueError("restricted sandbox diagnostic key required")
    r = client.get("https://api.stripe.com/v1/payment_intents/" + payment_id, auth=(key, ""))
    r.raise_for_status()
    item = r.json()
    if (
        not isinstance(item, dict)
        or item.get("livemode") is not False
        or item.get("id") != payment_id
        or item.get("object") != "payment_intent"
    ):
        raise ValueError("unexpected payment object")
    status = item.get("status")
    if not isinstance(status, str) or status not in STATUSES:
        raise ValueError("unknown payment state")
    error = item.get("last_payment_error")
    if error is None:
        error = {}
    if not isinstance(error, dict):
        raise ValueError("invalid payment error evidence")
    return {
        "status": status,
        "decline_code": safe_code(error.get("decline_code")),
        "amount": item.get("amount") if type(item.get("amount")) is int else None,
        "amount_received": item.get("amount_received")
        if type(item.get("amount_received")) is int
        else None,
        "currency": safe_code(item.get("currency")),
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
    }


def diagnose(evidence, current):
    event = evidence["event"]
    observed = event.get("status")
    kind = event["event_type"]
    refs = ["event:" + event["event_id"]]
    if current is None:
        label = "unknown"
        missing = ["Current Stripe PaymentIntent state"]
    else:
        refs.append("stripe:current_payment_state")
        state = current["status"]
        missing = []
        if state == "succeeded" and kind == "payment_intent.payment_failed":
            label = "payment_recovered"
        elif (
            kind == "payment_intent.created"
            and observed == "requires_payment_method"
            and state == "succeeded"
        ):
            label = "lifecycle_progressed"
        elif observed in {"succeeded", "canceled"} and state != observed:
            label = "state_mismatch"
        elif state == "processing":
            label = "pending"
        elif state != observed:
            label = "state_mismatch"
        elif (
            state == "requires_payment_method"
            and current.get("decline_code") == "insufficient_funds"
        ):
            label = "customer_decline"
        elif state == "succeeded":
            label = "success"
        else:
            label = "unknown"
            missing = ["Evidence sufficient to determine root cause"]
    runbook, recommendation = RUNBOOKS[label]
    return {
        "event_id": event["event_id"],
        "payment_id": event["payment_id"],
        "classification": label,
        "evidence_refs": refs,
        "runbook": runbook,
        "recommendation": recommendation,
        "missing_evidence": missing,
        "escalation_required": label in {"unknown", "state_mismatch"},
        "duplicate_deliveries_observed": max(0, evidence["deliveries"] - 1),
        "current_state": current,
        "observed_event_status": observed,
        "history": evidence["history"],
        "mode": "deterministic",
        "root_cause_established": label == "customer_decline",
    }


def model_review(report, client, key, model):
    # Model is advisory only: it may recommend escalation or accept the rules.
    # Never send identifiers, raw logs, metadata, or arbitrary external strings.
    state = (report["current_state"] or {}).get("status")
    data = {
        "classification": report["classification"],
        "current_status": state if state in STATUSES else None,
        "missing_evidence": bool(report["missing_evidence"]),
        "duplicate_deliveries": report["duplicate_deliveries_observed"],
    }
    r = client.post(
        "https://api.openai.com/v1/responses",
        headers={"Authorization": "Bearer " + key},
        json={
            "model": model,
            "store": False,
            "max_output_tokens": 200,
            "instructions": "Review the provided sanitized facts. Choose escalate if uncertainty or conflicting evidence warrants human review; otherwise agree. Never propose payment actions.",
            "input": json.dumps(data),
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "review",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "properties": {
                            "decision": {"type": "string", "enum": ["agree", "escalate"]}
                        },
                        "required": ["decision"],
                        "additionalProperties": False,
                    },
                }
            },
        },
    )
    r.raise_for_status()
    response = r.json()
    if not isinstance(response, dict) or response.get("status") != "completed":
        raise ValueError("incomplete model response")
    outputs = [
        c["text"]
        for item in response.get("output", [])
        if item.get("type") == "message"
        for c in item.get("content", [])
        if c.get("type") == "output_text"
    ]
    if len(outputs) != 1:
        raise ValueError("missing model review")
    decision = json.loads(outputs[0])
    if (
        not isinstance(decision, dict)
        or set(decision) != {"decision"}
        or decision["decision"] not in ("agree", "escalate")
    ):
        raise ValueError("invalid model review")
    return decision["decision"]


def investigate(event_id, review=False):
    evidence = history(event_id)
    if evidence is None:
        return None
    current = None
    with httpx.Client(timeout=8.0, follow_redirects=False, trust_env=False) as client:
        try:
            current = retrieve(
                evidence["event"]["payment_id"], os.getenv("STRIPE_DIAGNOSTIC_KEY"), client
            )
        except (ValueError, httpx.HTTPError, TypeError, AttributeError):
            pass
        report = diagnose(evidence, current)
        report["order_reconciliation"] = compare(evidence.get("order"), current)
        if evidence.get("order"):
            report["evidence_refs"].append("order:" + evidence["order"]["order_id"])
        report["escalation_required"] |= report["order_reconciliation"]["escalation_required"]
        if review:
            if os.getenv("ENABLE_AI_REVIEW") != "1":
                report["ai_review"] = "disabled"
            elif not os.getenv("OPENAI_API_KEY") or not os.getenv("OPENAI_MODEL"):
                report["ai_review"] = "not_configured"
            else:
                try:
                    decision = model_review(
                        report, client, os.environ["OPENAI_API_KEY"], os.environ["OPENAI_MODEL"]
                    )
                    report["ai_review"] = decision
                    report["mode"] = "deterministic_with_model_review"
                    report["escalation_required"] |= decision == "escalate"
                except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
                    report["ai_review"] = "unavailable"
                    report["escalation_required"] = True
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("event_id")
    parser.add_argument(
        "--ai-review", action="store_true", help="explicitly opt in to one bounded model call"
    )
    args = parser.parse_args()
    result = investigate(args.event_id, args.ai_review)
    if result is None:
        parser.error("event not found")
    print(json.dumps(result, default=str, indent=2))


if __name__ == "__main__":
    main()
