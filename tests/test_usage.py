"""Synthetic usage contracts and real local PostgreSQL replay tests."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app import main, usage

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)
START, END = usage.period("2026-11")


def event(**changes):
    return {
        "source": "synthetic_ai_usage",
        "usage_id": "usage_fixture",
        "account_id": "acct_demo_standard",
        "occurred_at": "2026-11-01T12:00:00Z",
        "input_tokens": 1000000,
        "output_tokens": 500000,
        **changes,
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"source": "real"},
        {"account_id": "acct_demo_missing"},
        {"usage_id": "bad"},
        {"occurred_at": "2026-11-01"},
        {"occurred_at": "2026-11-01T12:00:00-05:00"},
        {"occurred_at": "2027-01-02T00:00:00Z"},
        {"occurred_at": "2025-12-31T23:59:59Z"},
        {"input_tokens": -1},
        {"input_tokens": True},
        {"output_tokens": 100000001},
        {"input_tokens": 0, "output_tokens": 0},
        {"prompt": "not accepted"},
    ],
)
def test_invalid_event(changes):
    with pytest.raises(ValueError):
        usage.normalize(event(**changes), NOW)


@pytest.mark.parametrize(
    "month,start,end",
    [
        ("2026-11", "2026-11-01", "2026-12-01"),
        ("2026-12", "2026-12-01", "2027-01-01"),
        ("2028-02", "2028-02-01", "2028-03-01"),
    ],
)
def test_month_window(month, start, end):
    a, b = usage.period(month)
    assert a.date().isoformat() == start
    assert b.date().isoformat() == end


@pytest.mark.parametrize("month", ["2026-13", "2026-1", "invalid"])
def test_bad_month(month):
    with pytest.raises(ValueError):
        usage.period(month)


def test_event_time_pricing():
    original = usage.normalize(event(), NOW)
    changed = usage.normalize(event(occurred_at="2026-12-01T00:00:00Z"), NOW)
    pro = usage.normalize(event(account_id="acct_demo_pro"), NOW)
    assert (original["price_version"], original["input_rate"], original["output_rate"]) == (
        "2026-01",
        200,
        800,
    )
    assert (changed["price_version"], changed["input_rate"], changed["output_rate"]) == (
        "2026-12",
        250,
        900,
    )
    assert (pro["input_rate"], pro["output_rate"]) == (150, 600)


@given(st.integers(min_value=0, max_value=10**18))
def test_integer_rounding_invariant(n):
    amount = usage.round_minor(n)
    assert -500000 < amount * usage.UNITS - n <= 500000


def ingest(value):
    with main.connect() as conn:
        return usage.ingest(conn, value)


def get_report(month="2026-11", as_of=NOW, complete=True, account="acct_demo_standard"):
    with main.connect() as conn:
        return usage.report(conn, account, month, as_of, complete)


def test_concurrent_retries_and_conflict(isolated_db):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(ingest, [event()] * 8))
    assert results.count("accepted") == 1
    assert results.count("duplicate") == 7
    with pytest.raises(ValueError, match="different evidence"):
        ingest(event(output_tokens=500001))
    with pytest.raises(ValueError, match="different evidence"):
        ingest(event(account_id="acct_demo_pro"))
    with main.connect() as conn:
        row = conn.execute("SELECT * FROM usage_events").fetchone()
        assert row["output_tokens"] == 500000
        assert row["price_version"] == "2026-01"
        assert conn.execute("SELECT count(*) AS n FROM usage_events").fetchone()["n"] == 1
    result = get_report()
    assert result["usage_subtotal_minor_by_currency"] == {"cad": 600}
    assert result["lines"][0]["events"] == 1


def test_aggregate_rounding_and_account_isolation(isolated_db):
    for i in range(3):
        ingest(event(usage_id=f"usage_{i}", input_tokens=1000, output_tokens=0))
    ingest(event(usage_id="usage_pro", account_id="acct_demo_pro"))
    result = get_report()
    assert result["usage_subtotal_minor_by_currency"] == {"cad": 1}
    assert result["lines"][0]["events"] == 3
    assert get_report(account="acct_demo_pro")["usage_subtotal_minor_by_currency"] == {"cad": 450}


def test_receipt_cutoff_and_late_usage(isolated_db):
    ingest(event())
    # Set receipt times explicitly in isolated fixture; never update real ledger rows.
    with main.connect() as conn:
        conn.execute("UPDATE usage_events SET received_at=%s", (END + timedelta(days=2),))
    early = get_report(as_of=END)
    assert not early["lines"]
    assert "no_observed_usage" in early["coverage_blockers"]
    assert "period_not_mature" in early["coverage_blockers"]
    late = get_report(as_of=END + timedelta(days=3))
    assert late["late_events"] == 1 and late["review_required"]
    assert not late["coverage_blockers"]
    assert late["usage_subtotal_minor_by_currency"] == {"cad": 600}
    assert "source_completeness_not_attested" in get_report(complete=False)["coverage_blockers"]


def test_half_open_month_and_version(isolated_db):
    ingest(event(occurred_at="2026-11-01T00:00:00Z"))
    # A future fixture must not bypass ingestion; seed historical December in DB only
    # if the test clock is after the boundary. The pure pricing test covers December.
    assert get_report()["usage_subtotal_minor_by_currency"] == {"cad": 600}
    assert get_report(month="2026-12")["lines"] == []
    with pytest.raises(ValueError):
        get_report(account="acct_demo_missing")
    with pytest.raises(ValueError):
        get_report(as_of=NOW.replace(tzinfo=None))


def test_cli_and_file_bound(isolated_db, monkeypatch, capsys):
    path = ROOT / "examples/usage/request.json"
    monkeypatch.setattr(sys, "argv", ["usage", "ingest", str(path)])
    assert usage.main() == 0
    assert json.loads(capsys.readouterr().out)["status"] == "accepted"
    assert usage.main() == 0
    assert json.loads(capsys.readouterr().out)["status"] == "duplicate"
    monkeypatch.setattr(sys, "argv", ["usage", "report", "acct_demo_standard", "2026-11"])
    assert usage.main() == 2
    assert json.loads(capsys.readouterr().out)["usage_subtotal_minor_by_currency"] == {"cad": 600}
    monkeypatch.setattr(usage, "MAX_BYTES", 1)
    with pytest.raises(ValueError, match="too large"):
        usage.load(path)


def test_cli_fails_safely(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(sys, "argv", ["usage", "report", "acct_demo_standard", "2026-11"])
    with pytest.raises(SystemExit) as exc:
        usage.main()
    assert exc.value.code == 2
    assert "database unavailable" in capsys.readouterr().err
