from pathlib import Path

import pytest

from app.partner_reconcile import load, reconcile

ROOT = Path(__file__).resolve().parents[1]


def test_example_discrepancies():
    report = reconcile(
        load(ROOT / "examples/partner/internal.csv"), load(ROOT / "examples/partner/partner.csv")
    )
    assert report["provenance"] == "synthetic_fixture_only"
    assert report["matched_ids"] == 2
    assert report["discrepancy_ids"] == 4
    reasons = {d["transaction_id"]: d["reasons"] for d in report["differences"]}
    assert reasons["sim_002"] == ["amount_minor_mismatch"]
    assert reasons["sim_003"] == ["missing_partner"]
    assert reasons["sim_005"] == ["currency_mismatch"]
    assert reasons["sim_006"] == ["duplicate_partner", "missing_internal"]
    assert report["raw_control_totals"]["cad"]["raw_delta_minor"] == 500
    assert report["review_required"]


def test_identical_feeds():
    rows = load(ROOT / "examples/partner/internal.csv")
    report = reconcile(rows, rows)
    assert report["matched_ids"] == 5 and not report["review_required"]
    assert all(v["raw_delta_minor"] == 0 for v in report["raw_control_totals"].values())


@pytest.mark.parametrize(
    "row",
    [
        "sim_1,usd,2.5,capture",
        "sim_1,usd,-100,capture",
        "sim_1,usd,100,refund",
        "real_1,usd,100,capture",
        "sim_1,zzz,100,capture",
        "sim_1,usd,100,capture,extra",
    ],
)
def test_invalid_rows(tmp_path, row):
    f = tmp_path / "feed.csv"
    f.write_text("transaction_id,currency,amount_minor,kind\n" + row + "\n")
    with pytest.raises(ValueError):
        load(f)


def test_duplicate_on_both_sides_is_not_a_match():
    rows = [
        {"transaction_id": "sim_1", "currency": "cad", "kind": "capture", "amount_minor": 100}
    ] * 2
    report = reconcile(rows, rows)
    assert report["matched_ids"] == 0 and report["discrepancy_ids"] == 1
    assert report["differences"][0]["reasons"] == ["duplicate_internal", "duplicate_partner"]
