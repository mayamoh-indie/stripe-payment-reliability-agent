"""Register synthetic merchant order records; read-only reconciliation is separate."""

import argparse
import json
import re

from app.main import connect, identifier, initialize


def validate_order(order_id, payment_id, amount, currency, status):
    if not re.fullmatch(r"ord_[A-Za-z0-9_]{1,128}", order_id):
        raise ValueError("invalid order ID")
    identifier(payment_id, "pi_")
    if type(amount) is not int or not 0 < amount <= 99999999:
        raise ValueError("invalid minor-unit amount")
    if currency not in {"cad", "usd", "eur"} or status not in {
        "pending",
        "paid",
        "fulfilled",
        "canceled",
    }:
        raise ValueError("invalid currency or order status")


def register(order_id, payment_id, amount, currency, status):
    validate_order(order_id, payment_id, amount, currency, status)
    with connect() as conn:
        # Explicit operator fixture creation only. Never silently replace an order.
        conn.execute(
            """
            INSERT INTO merchant_orders(order_id,payment_id,amount,currency,status)
            VALUES (%s,%s,%s,%s,%s)
        """,
            (order_id, payment_id, amount, currency, status),
        )


def compare(order, current):
    if not order:
        return {
            "classification": "order_not_registered",
            "escalation_required": False,
            "recommendation": "Register the synthetic merchant order before evaluating consistency.",
        }
    if current is None or current.get("amount") is None or current.get("currency") is None:
        label, action = (
            "insufficient_evidence",
            "Retrieve current payment status, amount and currency.",
        )
    elif order["amount"] != current["amount"] or order["currency"] != current["currency"]:
        label, action = (
            "amount_currency_mismatch",
            "Review order and PaymentIntent amounts and currencies; do not fulfill.",
        )
    elif current["status"] == "succeeded" and current.get("amount_received") != order["amount"]:
        label, action = "received_amount_mismatch", "Review received amount; do not fulfill."
    elif current["status"] == "succeeded" and order["status"] == "canceled":
        label, action = (
            "canceled_order_paid",
            "Escalate payment on canceled order; do not fulfill or charge again.",
        )
    elif current["status"] == "succeeded" and order["status"] not in {"paid", "fulfilled"}:
        label, action = (
            "paid_order_not_updated",
            "Verify and reconcile the order; do not repeat the payment.",
        )
    elif order["status"] in {"paid", "fulfilled"} and current["status"] != "succeeded":
        label, action = (
            "premature_paid_order",
            "Escalate inconsistent paid/fulfilled status; do not trigger fulfillment.",
        )
    elif current["status"] == "processing" and order["status"] == "pending":
        label, action = "expected_async_pending", "Wait for terminal payment status."
    elif current["status"] == "succeeded":
        label, action = "consistent", "No order/payment status mismatch observed."
    else:
        label, action = "nonterminal_or_unpaid", "Monitor payment state; do not fulfill."
    return {
        "classification": label,
        "escalation_required": label
        in {
            "insufficient_evidence",
            "amount_currency_mismatch",
            "received_amount_mismatch",
            "paid_order_not_updated",
            "premature_paid_order",
            "canceled_order_paid",
        },
        "recommendation": action,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--order-id", required=True)
    parser.add_argument("--payment-id", required=True)
    parser.add_argument("--amount", required=True, type=int)
    parser.add_argument("--currency", default="cad")
    parser.add_argument("--status", default="pending")
    parser.add_argument("--synthetic-order", action="store_true", required=True)
    args = parser.parse_args()
    initialize()
    register(args.order_id, args.payment_id, args.amount, args.currency, args.status)
    print(json.dumps({"order_id": args.order_id, "registered": True}))


if __name__ == "__main__":
    main()
