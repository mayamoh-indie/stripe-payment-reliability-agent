"""Explicit opt-in sandbox card simulation. Run from host, not in the receiver."""

import argparse
import json
import os
import re
import sys

import stripe

METHODS = {"success": "pm_card_visa", "decline": "pm_card_chargeDeclinedInsufficientFunds"}


def sandbox_key(value):
    if not value or not value.startswith(("sk_test_", "rk_test_")):
        raise ValueError("Only a Stripe sandbox secret/restricted key is accepted")
    return value


def simulate(scenario, run_id, key):
    key = sandbox_key(key)
    if scenario not in METHODS or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id):
        raise ValueError("invalid scenario or run ID")
    try:
        p = stripe.PaymentIntent.create(
            amount=1000,
            currency="cad",
            automatic_payment_methods={"enabled": True, "allow_redirects": "never"},
            stripe_version="2026-09-30.endive",
            payment_method=METHODS[scenario],
            confirm=True,
            api_key=key,
            idempotency_key=f"reliability-{scenario}-{run_id}",
        )
    except stripe.CardError as exc:
        err = exc.error
        pi = getattr(err, "payment_intent", None)
        return {
            "scenario": scenario,
            "outcome": "declined",
            "payment_id": getattr(pi, "id", None),
            "code": getattr(err, "code", None),
            "decline_code": getattr(err, "decline_code", None),
        }
    if p.get("livemode") is not False:
        raise RuntimeError("unexpected payment mode")
    return {"scenario": scenario, "outcome": p.status, "payment_id": p.id}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=METHODS)
    parser.add_argument(
        "--run-id", required=True, help="reuse for an identical retry; new value for a new payment"
    )
    parser.add_argument("--execute-sandbox", action="store_true", required=True)
    args = parser.parse_args()
    try:
        result = simulate(args.scenario, args.run_id, os.environ.get("STRIPE_SANDBOX_KEY"))
    except (ValueError, stripe.StripeError, RuntimeError):
        print(
            "Sandbox request failed; inspect the sandbox dashboard and local configuration.",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result))
    expected = "succeeded" if args.scenario == "success" else "declined"
    return int(
        result["outcome"] != expected
        or (args.scenario == "decline" and result.get("decline_code") != "insufficient_funds")
    )


if __name__ == "__main__":
    sys.exit(main())
