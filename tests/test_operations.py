import logging
import os
import time
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from app import main, notify, operations


def report(eid):
    return {
        "event_id": eid,
        "classification": "unknown",
        "runbook": "RB-05",
        "escalation_required": True,
        "order_reconciliation": {"classification": "insufficient_evidence"},
    }


def test_ops_requires_auth(monkeypatch):
    monkeypatch.setenv("OPS_API_TOKEN", "fixture")
    monkeypatch.setattr(operations, "process", lambda eid: True)
    client = TestClient(operations.app)
    assert client.post("/internal/incidents/evt_fixture").status_code == 401
    assert client.post(
        "/internal/incidents/evt_fixture", headers={"Authorization": "Bearer fixture"}
    ).json() == {"event_id": "evt_fixture", "accepted": True}


def test_discord_no_mentions():
    result = notify.payload(
        {"event_id": "evt_fixture", "channel": "discord", "report": report("evt_fixture")}
    )
    assert result["allowed_mentions"] == {"parse": []}


def test_gitlab_issue_confidential():
    result = notify.payload(
        {"event_id": "evt_fixture", "channel": "gitlab", "report": report("evt_fixture")}
    )
    assert result["confidential"] is True


def test_notification_timeout_is_uncertain():
    job = {"event_id": "evt_fixture", "channel": "gitlab", "report": report("evt_fixture")}

    def fail(req):
        raise httpx.ReadTimeout("fixture")

    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        assert notify.deliver(client, job, ("https://gitlab.com/api/v4/projects/1/issues", {})) == (
            "uncertain",
            None,
        )


def test_notification_ack():
    job = {"event_id": "evt_fixture", "channel": "discord", "report": report("evt_fixture")}
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"id": "123"}))
    ) as client:
        assert notify.deliver(client, job, ("https://discord.com/api/webhooks/123/test", {})) == (
            "sent",
            "123",
        )


def test_untrusted_url_rejected(monkeypatch):
    monkeypatch.setenv("ENABLE_DISCORD", "1")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://example.com/api/webhooks/123/test")
    with pytest.raises(ValueError):
        notify.config()


def test_persistence_dedup_and_claim():
    if not os.getenv("DATABASE_URL"):
        if os.getenv("REQUIRE_DB") == "1":
            pytest.fail("database required")
        pytest.skip("database not configured")
    for i in range(30):
        try:
            main.initialize()
            break
        except psycopg.OperationalError:
            if i == 29:
                raise
            time.sleep(1)
    eid = "evt_" + uuid4().hex
    main.persist(
        {
            "event_id": eid,
            "event_type": "payment_intent.payment_failed",
            "payment_id": "pi_fixture",
            "created": 1700000000,
            "status": "requires_payment_method",
            "method": "card",
            "currency": "cad",
            "decline_code": None,
            "error_code": None,
        }
    )
    operations.persist_report(eid, report(eid), ["discord", "gitlab"])
    operations.persist_report(eid, report(eid), ["discord", "gitlab"])
    with main.connect() as conn:
        assert (
            conn.execute(
                "SELECT count(*) n FROM incident_reports WHERE event_id=%s", (eid,)
            ).fetchone()["n"]
            == 1
        )
        assert (
            conn.execute(
                "SELECT count(*) n FROM notification_jobs WHERE event_id=%s", (eid,)
            ).fetchone()["n"]
            == 2
        )
    job = notify.claim({"discord": None})
    assert job["event_id"] == eid
    assert notify.claim({"discord": None}) is None


@pytest.mark.parametrize("status", [200, 500])
def test_discord_transport_logs_do_not_leak(caplog, status, monkeypatch):
    for name in ("httpx", "httpcore"):
        monkeypatch.setattr(logging.getLogger(name), "level", logging.INFO)
    caplog.set_level(logging.INFO)
    notify.configure_logging()
    secret = "synthetic_webhook_secret"
    job = {"event_id": "evt_fixture", "channel": "discord", "report": report("evt_fixture")}
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(status, json={"id": "123"}))
    ) as client:
        outcome, _ = notify.deliver(
            client, job, ("https://discord.com/api/webhooks/123/" + secret, {})
        )
    assert outcome == ("sent" if status == 200 else "uncertain")
    assert secret not in caplog.text
