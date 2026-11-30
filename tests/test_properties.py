"""Generated invariants: local data only, no provider calls."""

from hypothesis import given, settings
from hypothesis import strategies as st

from app.main import identifier
from app.orders import compare
from app.partner_reconcile import reconcile

identifiers = st.text(
    alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_",
    min_size=1,
    max_size=128,
)


@given(identifiers)
@settings(max_examples=100, derandomize=True, deadline=None)
def test_identifier_roundtrip(suffix):
    value = "evt_" + suffix
    assert identifier(value, "evt_") == value


@given(
    st.lists(
        st.tuples(
            st.sampled_from(["cad", "usd", "eur"]), st.integers(min_value=1, max_value=999999)
        ),
        max_size=25,
    )
)
@settings(max_examples=100, derandomize=True, deadline=None)
def test_reconciliation_conserves_currency_totals(entries):
    rows = [
        {
            "transaction_id": f"sim_{i}",
            "currency": currency,
            "amount_minor": amount,
            "kind": "capture",
        }
        for i, (currency, amount) in enumerate(entries)
    ]
    report = reconcile(rows, list(reversed(rows)))
    assert not report["review_required"]
    assert report["matched_ids"] == len(rows)
    for currency, total in report["raw_control_totals"].items():
        expected = sum(row["amount_minor"] for row in rows if row["currency"] == currency)
        assert total["internal"] == total["partner"] == expected
        assert total["raw_delta_minor"] == 0


@given(st.integers(min_value=1, max_value=999999), st.sampled_from(["cad", "usd", "eur"]))
@settings(max_examples=100, derandomize=True, deadline=None)
def test_duplicate_cannot_be_counted_as_matched(amount, currency):
    row = {
        "transaction_id": "sim_duplicate",
        "currency": currency,
        "amount_minor": amount,
        "kind": "capture",
    }
    report = reconcile([row], [row, row])
    assert report["matched_ids"] == 0
    assert report["review_required"]
    assert report["raw_control_totals"][currency]["raw_delta_minor"] == -amount


@given(st.integers(min_value=1, max_value=999999), st.sampled_from(["paid", "fulfilled"]))
@settings(max_examples=100, derandomize=True, deadline=None)
def test_nonterminal_payment_never_validates_paid_order(amount, status):
    order = {"amount": amount, "currency": "cad", "status": status}
    current = {"amount": amount, "currency": "cad", "status": "processing"}
    assert compare(order, current)["escalation_required"]
