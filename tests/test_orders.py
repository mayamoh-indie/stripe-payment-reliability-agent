from unittest.mock import patch

import pytest

from app import acss, orders


@pytest.mark.parametrize(
    "order,current,label",
    [
        (None, None, "order_not_registered"),
        ({"amount": 1000, "currency": "cad", "status": "pending"}, None, "insufficient_evidence"),
        (
            {"amount": 1000, "currency": "cad", "status": "pending"},
            {"amount": 1000, "currency": "cad", "status": "processing"},
            "expected_async_pending",
        ),
        (
            {"amount": 1000, "currency": "cad", "status": "pending"},
            {"amount": 1000, "amount_received": 1000, "currency": "cad", "status": "succeeded"},
            "paid_order_not_updated",
        ),
        (
            {"amount": 1000, "currency": "cad", "status": "fulfilled"},
            {"amount": 1000, "currency": "cad", "status": "processing"},
            "premature_paid_order",
        ),
        (
            {"amount": 1000, "currency": "cad", "status": "paid"},
            {"amount": 900, "currency": "cad", "status": "succeeded"},
            "amount_currency_mismatch",
        ),
        (
            {"amount": 1000, "currency": "cad", "status": "paid"},
            {"amount": 1000, "amount_received": 900, "currency": "cad", "status": "succeeded"},
            "received_amount_mismatch",
        ),
        (
            {"amount": 1000, "currency": "cad", "status": "paid"},
            {"amount": 1000, "amount_received": 1000, "currency": "cad", "status": "succeeded"},
            "consistent",
        ),
    ],
)
def test_compare(order, current, label):
    assert orders.compare(order, current)["classification"] == label


def test_acss_key_guard():
    with patch("stripe.checkout.Session.create") as create:
        with pytest.raises(ValueError):
            acss.create_checkout("demo1", "sk_live_fixture", "pmc_fixture")
        create.assert_not_called()


def test_acss_checkout_params():
    with patch("stripe.checkout.Session.create") as create:
        create.return_value.get.side_effect = {
            "livemode": False,
            "payment_method_types": ["acss_debit"],
        }.get
        create.return_value.id = "cs_test_fixture"
        create.return_value.url = "https://checkout.stripe.com/fixture"
        result = acss.create_checkout("demo1", "sk_test_fixture", "pmc_fixture")
        assert result["session_id"] == "cs_test_fixture"
        kw = create.call_args.kwargs
        assert kw["payment_method_configuration"] == "pmc_fixture"
        assert "payment_method_types" not in kw
        assert kw["line_items"][0]["price_data"]["currency"] == "cad"
        assert kw["idempotency_key"] == "reliability-acss-demo1"


def test_order_validation():
    with pytest.raises(ValueError):
        orders.validate_order("ord_1", "pi_1", -1, "cad", "pending")


def test_canceled_order_with_success_requires_escalation():
    result = orders.compare(
        {"amount": 1000, "currency": "cad", "status": "canceled"},
        {"amount": 1000, "amount_received": 1000, "currency": "cad", "status": "succeeded"},
    )
    assert result["classification"] == "canceled_order_paid"
    assert result["escalation_required"]
    assert "do not fulfill" in result["recommendation"]
