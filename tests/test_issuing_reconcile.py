"""Window, sign, completeness and SQL trend coverage; no external calls."""

import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from app import issuing, main
from app import issuing_anomalies as trends
from app import issuing_reconcile as rec

DAY = "2026-11-01"
START, END = rec.window(DAY)
AS_OF = END + timedelta(days=2)
ROOT = Path(__file__).resolve().parents[1]


def feed(rows=None, complete=True):
    rows = [] if rows is None else rows
    return {
        "source": "synthetic_partner_fixture",
        "day": DAY,
        "complete": complete,
        "row_count": len(rows),
        "rows": rows,
    }


def partner(oid="ipi_capture", amount=1000, kind="capture", currency="usd"):
    return {"transaction_id": oid, "currency": currency, "amount_minor": amount, "kind": kind}


def snapshot(oid="ipi_capture", amount=-1000, kind="capture", **updates):
    return {
        "object_id": oid,
        "stripe_created": START,
        "received_at": AS_OF,
        "amount_minor": amount,
        "currency": "usd",
        "transaction_type": kind,
        "authorization_id": "iauth_demo",
        **updates,
    }


@pytest.mark.parametrize(
    "change",
    [
        {"source": "real_partner"},
        {"day": "20261101"},
        {"complete": 1},
        {"row_count": 1},
        {"rows": None},
        {"extra": "not allowed"},
    ],
)
def test_manifest_rejects_invalid_metadata(change):
    with pytest.raises(ValueError):
        rec.validate_feed({**feed(), **change})


@pytest.mark.parametrize(
    "changes",
    [
        {"transaction_id": "pi_wrong"},
        {"amount_minor": True},
        {"amount_minor": 0},
        {"amount_minor": -100},
        {"kind": "unknown"},
        {"currency": "USD"},
        {"extra": "not allowed"},
    ],
)
def test_manifest_rejects_bad_rows(changes):
    with pytest.raises(ValueError):
        rec.validate_feed(feed([{**partner(), **changes}]))


def test_mapped_signs_and_currency():
    rows = [
        snapshot(),
        snapshot("ipi_refund", 200, "refund"),
        snapshot("ipi_eur", -300, currency="eur"),
    ]
    partners = [
        partner(),
        partner("ipi_refund", -200, "refund"),
        partner("ipi_eur", 300, currency="eur"),
    ]
    report = rec.reconcile_day(feed(partners), rows, AS_OF, True)
    assert not report["review_required"]
    totals = report["comparison"]["raw_control_totals"]
    assert totals["usd"]["internal"] == 800
    assert totals["eur"]["internal"] == 300
    assert report["late_snapshot_count"] == 3


def test_quarantine_and_duplicate_partner_rows():
    rows = [snapshot(), snapshot(amount=-500), snapshot("ipi_wrong", 100), snapshot("ipi_ok")]
    partners = [partner(), partner("ipi_wrong"), partner("ipi_ok"), partner("ipi_ok")]
    report = rec.reconcile_day(feed(partners), rows, AS_OF, True)
    assert report["review_required"]
    assert report["quarantined_objects"] == {
        "ipi_capture": "conflicting_latest_snapshots",
        "ipi_wrong": "unsupported_or_zero_provider_sign",
    }
    assert report["excluded_partner_rows"] == 2
    assert report["comparison"]["differences"][0]["reasons"] == ["duplicate_partner"]


def test_previous_snapshot_not_double_counted():
    rows = [snapshot(amount=-800), snapshot(stripe_created=START + timedelta(seconds=1))]
    report = rec.reconcile_day(feed([partner()]), rows, AS_OF, True)
    assert report["comparison"]["matched_ids"] == 1


def test_provisional_and_bound(monkeypatch):
    report = rec.reconcile_day(feed([partner()], False), [], END, False)
    assert report["comparison"]["candidate_discrepancies_only"]
    assert len(report["coverage_blockers"]) == 3
    assert report["comparison"]["differences"][0]["reasons"] == ["missing_internal"]
    monkeypatch.setattr(rec, "MAX_ROWS", 1)
    report = rec.reconcile_day(feed(), [snapshot(), snapshot()], AS_OF, True)
    assert report["comparison"] is None and report["review_required"]
    assert "snapshot_limit_exceeded" in report["coverage_blockers"]
    with pytest.raises(ValueError):
        rec.reconcile_day(feed(), [], AS_OF.replace(tzinfo=None))


def test_load_and_byte_limit(monkeypatch):
    path = ROOT / "examples/partner/issuing-day.json"
    assert rec.load(path)["row_count"] == 3
    monkeypatch.setattr(rec, "MAX_BYTES", 1)
    with pytest.raises(ValueError, match="byte limit"):
        rec.load(path)


def test_cli_mocked_read(monkeypatch, capsys, tmp_path):
    path = tmp_path / "feed.json"
    path.write_text(json.dumps(feed([partner()])))
    monkeypatch.setattr(sys, "argv", ["reconcile", str(path), "--internal-complete"])
    monkeypatch.setattr(rec, "connect", main.connect)
    # No database configuration must fail without printing secrets.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit) as exc:
        rec.main()
    assert exc.value.code == 2
    assert "database unavailable" in capsys.readouterr().err


def event(oid, eid, at, kind="transaction", approved=True, event_suffix="created"):
    obj = {
        "id": oid,
        "object": "issuing." + kind,
        "livemode": False,
        "amount": -1000 if kind == "transaction" else 1000,
        "merchant_amount": -1000 if kind == "transaction" else 1000,
        "currency": "usd",
        "merchant_currency": "usd",
    }
    if kind == "transaction":
        obj.update(authorization="iauth_demo", type="capture")
    else:
        obj.update(status="pending", approved=approved)
    return issuing.normalize(
        {
            "id": eid,
            "type": f"issuing_{kind}.{event_suffix}",
            "livemode": False,
            "created": int(at.timestamp()),
            "data": {"object": obj},
        }
    )


def test_sql_cohort_and_daily_counts(isolated_db):
    # Set receipt time explicitly to make the as-of boundary reproducible.
    with main.connect() as conn:
        for item in [
            event("ipi_capture", "evt_one", START),
            event("ipi_capture", "evt_two", START + timedelta(seconds=1), event_suffix="updated"),
            event("ipi_outside", "evt_three", END),
            event("ipi_old", "evt_four", START - timedelta(seconds=1)),
            event("ipi_old", "evt_five", START, event_suffix="updated"),
            event("iauth_demo", "evt_auth", START, "authorization", False),
            event("iauth_demo", "evt_auth_dup", START, "authorization", False),
            event("ipi_not_yet_seen", "evt_late", START),
        ]:
            issuing.persist(conn, item)
        conn.execute("UPDATE issuing_events SET received_at=%s", (AS_OF,))
        conn.execute(
            "UPDATE issuing_events SET received_at=%s WHERE event_id='evt_late'",
            (AS_OF + timedelta(seconds=1),),
        )
    with main.connect() as conn:
        rows = rec.observed_rows(conn, START, END, AS_OF)
    assert {row["object_id"] for row in rows} == {"ipi_capture"}
    assert len(rows) == 2
    assert not rec.reconcile_day(feed([partner()]), rows, AS_OF, True)["review_required"]
    with main.connect() as conn:
        daily = trends.observed_daily(conn, DAY, AS_OF)
    day = next(row for row in daily if str(row["day"]) == DAY)
    assert day["transactions"] == 1
    assert day["authorizations"] == day["declines"] == 1
    assert day["ambiguous"] == 0


def metric_rows(volume=100, auth=100, declines=5, ambiguous=0):
    rows = [
        {
            "day": (START.date() - timedelta(days=i)).isoformat(),
            "transactions": 100,
            "authorizations": 100,
            "declines": 5,
            "ambiguous": 0,
        }
        for i in range(1, 8)
    ]
    rows.append(
        {
            "day": DAY,
            "transactions": volume,
            "authorizations": auth,
            "declines": declines,
            "ambiguous": ambiguous,
        }
    )
    return rows, {row["day"] for row in rows}


@pytest.mark.parametrize("volume", [50, 200])
def test_volume_and_decline_thresholds(volume):
    rows, complete = metric_rows(volume=volume, declines=20)
    result = trends.assess(DAY, rows, complete, AS_OF)
    assert result["alerts"] == [
        "observed_transaction_volume_shift",
        "observed_authorization_decline_rate_spike",
    ]


def test_healthy_trends_and_abstention():
    rows, complete = metric_rows()
    assert not trends.assess(DAY, rows, complete, AS_OF)["review_required"]
    assert trends.assess(DAY, rows, complete - {DAY}, AS_OF)["missing_or_unattested_days"] == [DAY]
    assert not trends.assess(DAY, rows, complete, END)["window_mature"]
    rows[-1]["authorizations"] = 1
    assert trends.assess(DAY, rows, complete, AS_OF)["unassessed_metrics"] == [
        "authorization_decline_rate"
    ]
    for row in rows[:-1]:
        row["transactions"] = 1
    assert trends.assess(DAY, rows, complete, AS_OF)["unassessed_metrics"] == [
        "transaction_volume",
        "authorization_decline_rate",
    ]


def test_anomaly_cli(isolated_db, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["anomalies", DAY])
    assert trends.main() == 2
    assert json.loads(capsys.readouterr().out)["missing_or_unattested_days"]
