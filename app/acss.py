"""Create a hosted ACSS checkout session in an explicitly selected sandbox."""

import argparse
import json
import os
import re
import sys

import stripe

from app.simulate import sandbox_key


def create_checkout(run_id, key, configuration):
    key = sandbox_key(key)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id):
        raise ValueError("invalid run ID")
    if not isinstance(configuration, str) or not re.fullmatch(
        r"pmc_[A-Za-z0-9_]{1,128}", configuration
    ):
        raise ValueError("sandbox ACSS-only payment method configuration required")
    session = stripe.checkout.Session.create(
        mode="payment",
        payment_method_configuration=configuration,
        stripe_version="2026-09-30.endive",
        payment_method_options={
            "acss_debit": {
                "mandate_options": {"payment_schedule": "sporadic", "transaction_type": "personal"}
            }
        },
        line_items=[
            {
                "price_data": {
                    "currency": "cad",
                    "unit_amount": 1000,
                    "product_data": {"name": "Sandbox reliability demo"},
                },
                "quantity": 1,
            }
        ],
        client_reference_id=run_id,
        success_url="http://localhost:8000/healthz",
        cancel_url="http://localhost:8000/healthz",
        api_key=key,
        idempotency_key="reliability-acss-" + run_id,
    )
    if session.get("livemode") is not False:
        raise RuntimeError("unexpected checkout mode")
    if session.get("payment_method_types") != ["acss_debit"]:
        raise RuntimeError("checkout did not resolve to ACSS only")
    return {"session_id": session.id, "checkout_url": session.url, "run_id": run_id}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--payment-method-configuration", required=True)
    parser.add_argument("--execute-sandbox", action="store_true", required=True)
    args = parser.parse_args()
    try:
        result = create_checkout(
            args.run_id, os.getenv("STRIPE_SANDBOX_KEY"), args.payment_method_configuration
        )
    except (ValueError, RuntimeError, stripe.StripeError):
        print(
            "Sandbox checkout could not be created. Verify ACSS eligibility and key permissions.",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
