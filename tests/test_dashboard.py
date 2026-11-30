"""Read-only dashboard, local evidence and authentication regression tests."""

import json
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import dashboard, main

NOW = datetime(2026, 11, 17, 20, tzinfo=timezone.utc)


def write(path, data):
    path.write_text(json.dumps(data))


def test_empty_snapshot_and_read_only_transaction(isolated_db):
    with main.connect() as conn:
        result = dashboard.snapshot(conn)
        assert (
            conn.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"] == "on"
        )
        assert conn.execute("SHOW transaction_isolation").fetchone()["transaction_isolation"] == (
            "repeatable read"
        )
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("DELETE FROM payment_events")
    assert all(s["state"] == "no_recent_evidence" for s in result["sections"].values())
    assert result["outstanding"]["pending_dispatch"] == 0
    assert result["outstanding"]["oldest_pending_seconds"] is None
    assert result["provenance"] == "local_lab_database_including_possible_test_fixtures"


def test_snapshot_counts_only_recent_receipts_but_keeps_old_pending(isolated_db):
    with main.connect() as conn:
        conn.execute(
            """
            INSERT INTO payment_events(event_id,event_type,payment_id,stripe_created,received_at)
            VALUES ('evt_recent','payment_intent.payment_failed','pi_demo',now(),now()),
              ('evt_retry','payment_intent.succeeded','pi_demo',now(),now()),
              ('evt_old','payment_intent.payment_failed','pi_old',now(),now()-interval '2 days')
            """
        )
        conn.execute(
            """
            INSERT INTO outbox(event_id,created_at,dead_lettered_at)
            VALUES ('evt_old',now()-interval '2 days',NULL),
              ('evt_recent',now(),now())
            """
        )
        conn.execute(
            """
            INSERT INTO issuing_events(event_id,event_type,object_id,object_kind,stripe_created,
                amount_minor,currency,merchant_amount_minor,merchant_currency,transaction_type)
            VALUES ('evt_issuing','issuing_transaction.created','ipi_demo','transaction',
                now(),-100,'cad',-100,'cad','capture')
            """
        )
        conn.execute(
            """
            INSERT INTO usage_events(usage_id,account_id,occurred_at,input_tokens,output_tokens,
                plan,price_version,input_rate,output_rate,currency)
            VALUES ('usage_demo','acct_demo_standard',now(),100,20,'standard','2026-01',200,800,'cad')
            """
        )
        conn.execute(
            """
            INSERT INTO billing_deliveries(usage_id,dimension,identifier,customer_id,meter_id,
                price_id,event_name,tokens,event_timestamp,status)
            VALUES ('usage_demo','input','fixture','cus_demo','mtr_demo',
                'price_demo','lab_input',100,1,'uncertain')
            """
        )
    with main.connect() as conn:
        result = dashboard.snapshot(conn)
    payments = result["sections"]["payments"]
    assert payments["state"] == "observed"
    assert payments["counts"] == {"events": 2, "payment_objects": 1, "failure_events": 1}
    assert result["sections"]["issuing"]["counts"]["observed_unlinked_objects"] == 1
    assert result["sections"]["usage"]["counts"]["output_tokens"] == 20
    assert result["outstanding"]["pending_dispatch"] == 1
    assert result["outstanding"]["dead_letters"] == 1
    assert result["outstanding"]["oldest_pending_seconds"] >= 172800
    assert result["outstanding"]["uncertain_meter_claims"] == 1
    assert result["outstanding"]["accepted_meter_claims"] == 0


def test_readiness_uses_current_time_and_candidate(tmp_path):
    sha = "a" * 40
    manifest = {
        "environment": "sandbox",
        "candidate_sha": sha,
        "as_of": NOW.isoformat(),
        "evidence": {},
        "approvals": {},
    }
    write(tmp_path / "manifest.json", manifest)
    assert dashboard.evidence_section(None, sha, NOW)["state"] == "not_configured"
    assert dashboard.evidence_section(tmp_path, "b" * 40, NOW)["state"] == (
        "invalid_or_unavailable"
    )
    report = dashboard.evidence_section(tmp_path, sha, NOW)
    assert report["decision"] == "NO_GO"
    assert report["blockers"] == 14
    assert report["state"] == "local_attestations_unverified"


def test_migration_summary_excludes_raw_records(tmp_path):
    path = tmp_path / "migration-rehearsal.json"
    data = {
        "provenance": "synthetic_migration_dry_run",
        "source_rows": 2,
        "staged_rows": 2,
        "blockers": [],
        "ready_for_rehearsal": True,
        "staged_events": ["must not appear"],
    }
    write(path, data)
    assert dashboard.migration_section(None)["state"] == "not_configured"
    assert dashboard.migration_section(tmp_path) == {
        "state": "synthetic_artifact_unverified",
        "source_rows": 2,
        "staged_rows": 2,
        "blocker_count": 0,
        "ready_for_rehearsal": True,
    }
    write(path, {**data, "staged_rows": 3})
    assert dashboard.migration_section(tmp_path)["state"] == "invalid_or_unavailable"
    path.unlink()
    assert dashboard.migration_section(tmp_path)["state"] == "invalid_or_unavailable"


@pytest.mark.parametrize(
    "kind,provenance,time_key,lists",
    [
        (
            "partner",
            "synthetic_partner_vs_observed_issuing_webhooks",
            "observed_as_of",
            ["coverage_blockers"],
        ),
        (
            "anomalies",
            "observed_created_webhook_objects_with_operator_attestation",
            "observed_as_of",
            ["alerts", "missing_or_unattested_days", "unassessed_metrics"],
        ),
        (
            "billing",
            "local_rating_vs_sandbox_provider_evidence",
            "observed_at",
            ["blockers", "candidate_findings"],
        ),
    ],
)
def test_operator_report_freshness_and_minimization(tmp_path, kind, provenance, time_key, lists):
    path = tmp_path / (kind + ".json")
    record = {
        "provenance": provenance,
        time_key: NOW.isoformat(),
        "review_required": True,
        "raw": "private fixture",
        **{key: ["fixture"] for key in lists},
    }
    write(path, record)
    result = dashboard.report_section(tmp_path, kind, NOW)
    assert result["state"] == "operator_report_unverified"
    assert result["review_required"]
    assert "raw" not in result
    assert all(result[key + "_count"] == 1 for key in lists)
    assert dashboard.report_section(tmp_path, kind, NOW + timedelta(days=2))["state"] == (
        "stale_or_future_report"
    )
    assert dashboard.report_section(tmp_path, kind, NOW - timedelta(seconds=1))["state"] == (
        "stale_or_future_report"
    )
    write(path, {**record, lists[0]: 1})
    assert dashboard.report_section(tmp_path, kind, NOW)["state"] == "invalid_or_unavailable"


def test_symlink_reports_rejected(tmp_path):
    target = tmp_path / "target.json"
    target.write_text("{}")
    (tmp_path / "manifest.json").symlink_to(target)
    (tmp_path / "migration-rehearsal.json").symlink_to(target)
    (tmp_path / "billing.json").symlink_to(target)
    assert dashboard.evidence_section(tmp_path, "a" * 40, NOW)["state"] == (
        "invalid_or_unavailable"
    )
    assert dashboard.migration_section(tmp_path)["state"] == "invalid_or_unavailable"
    assert dashboard.report_section(tmp_path, "billing", NOW)["state"] == "invalid_or_unavailable"


def test_browser_and_json_authentication(isolated_db, monkeypatch):
    monkeypatch.setenv("DASHBOARD_TOKEN", "fixture-token")
    monkeypatch.delenv("DASHBOARD_EVIDENCE_DIR", raising=False)
    client = TestClient(dashboard.app)
    for path in ("/", "/api/summary"):
        assert client.get(path).status_code == 401
        assert client.get(path, auth=("wrong", "fixture-token")).status_code == 401
        assert client.get(path, auth=("dashboard", "wrong")).status_code == 401
        assert client.get(path, headers={"Authorization": "Basic invalid!"}).status_code == 401
    response = client.get("/", auth=("dashboard", "fixture-token"))
    assert response.status_code == 200
    assert "Financial Integration" in response.text
    assert "NO_GO" in response.text
    assert "fixture-token" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-frame-options"] == "DENY"
    data = client.get("/api/summary", auth=("dashboard", "fixture-token")).json()
    assert data["readiness"]["decision"] == "NO_GO"
    assert data["billing"]["state"] == "not_configured"
    assert client.post("/api/summary").status_code == 405
    assert client.get("/docs").status_code == 404


def test_missing_token_and_database_failure(monkeypatch):
    client = TestClient(dashboard.app)
    monkeypatch.delenv("DASHBOARD_TOKEN", raising=False)
    assert client.get("/").status_code == 503
    monkeypatch.setenv("DASHBOARD_TOKEN", "fixture-token")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    auth = ("dashboard", "fixture-token")
    assert client.get("/", auth=auth).status_code == 503
    assert client.get("/api/summary", auth=auth).json() == {"state": "database_unavailable"}


def test_html_escapes_dynamic_content():
    rendered = dashboard.table({"<script>": "<img onerror=alert(1)>", "unknown": None})
    assert "<script>" not in rendered and "<img" not in rendered
    assert "&lt;script&gt;" in rendered and "Not observed" in rendered
