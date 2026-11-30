"""Failure-path and database integration tests with isolated synthetic evidence."""

import hashlib
import hmac
import json
import time

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from app import agent_api, investigate, main, notify, operations, orders, worker


def record(eid="evt_review", created=1700000000):
    return {
        "event_id": eid,
        "event_type": "payment_intent.payment_failed",
        "payment_id": "pi_review",
        "created": created,
        "status": "requires_payment_method",
        "method": "card",
        "currency": "cad",
        "decline_code": "insufficient_funds",
        "error_code": "card_declined",
    }


def test_real_db_history_and_incident_lifecycle(isolated_db, monkeypatch):
    for i in range(22):
        assert main.persist(record(f"evt_review_{i}", 1700000000 + i))
    assert not main.persist(record("evt_review_21"))
    assert investigate.history("evt_missing") is None
    orders.register("ord_review", "pi_review", 1000, "cad", "pending")
    with pytest.raises(psycopg.errors.UniqueViolation):
        orders.register("ord_again", "pi_review", 1000, "cad", "paid")
    evidence = investigate.history("evt_review_21")
    assert len(evidence["history"]) == 20
    assert evidence["history"][0]["event_id"] == "evt_review_21"
    assert evidence["deliveries"] == 2
    assert evidence["order"]["status"] == "pending"
    monkeypatch.setenv("ENABLE_DISCORD", "1")
    monkeypatch.setenv("ENABLE_GITLAB", "0")
    monkeypatch.setattr(
        investigate,
        "retrieve",
        lambda *args: {
            "status": "succeeded",
            "amount": 1000,
            "amount_received": 1000,
            "currency": "cad",
        },
    )
    assert operations.process("evt_review_21")
    assert not operations.process("evt_missing")
    monkeypatch.setattr(
        operations, "investigate", lambda *args, **kw: pytest.fail("duplicate investigated")
    )
    assert operations.process("evt_review_21")
    with main.connect() as conn:
        saved = conn.execute("SELECT report FROM incident_reports").fetchone()["report"]
        assert saved["classification"] == "payment_recovered"
        assert saved["order_reconciliation"]["classification"] == "paid_order_not_updated"
        assert "order:ord_review" in saved["evidence_refs"]
        assert saved["escalation_required"]

    def ack(req):
        assert req.url.params["wait"] == "true"
        assert "evt_review_21" in json.loads(req.content)["content"]
        return httpx.Response(200, json={"id": "123"})

    with httpx.Client(transport=httpx.MockTransport(ack)) as client:
        dest = {"discord": ("https://discord.com/api/webhooks/123/fixture", {})}
        assert notify.run_once(client, dest)
        assert not notify.run_once(client, dest)
        assert not notify.run_once(client, {})
    with main.connect() as conn:
        job = conn.execute("SELECT * FROM notification_jobs").fetchone()
        assert job["status"] == "sent" and job["remote_id"] == "123"
        assert job["claimed_at"] is not None and job["finished_at"] is not None


@pytest.mark.parametrize("response", [[], {"event_id": "evt_wrong", "accepted": True}])
def test_wrong_ack_dead_letters_at_limit(isolated_db, response):
    main.persist(record())
    with main.connect() as conn:
        conn.execute("UPDATE outbox SET attempts=%s", (worker.MAX_ATTEMPTS - 1,))
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=response))
    ) as client:
        assert worker.dispatch_once(client, "http://n8n.local/webhook", "fixture")
        assert not worker.dispatch_once(client, "http://n8n.local/webhook", "fixture")
    with main.connect() as conn:
        row = conn.execute("SELECT * FROM outbox").fetchone()
        assert row["attempts"] == worker.MAX_ATTEMPTS
        assert row["dead_lettered_at"] is not None and row["dispatched_at"] is None


def test_uncertain_notification_is_not_automatically_retried(isolated_db):
    main.persist(record())
    operations.persist_report(
        "evt_review",
        {
            "event_id": "evt_review",
            "classification": "unknown",
            "runbook": "RB-05",
            "escalation_required": True,
        },
        ["gitlab"],
    )

    def timeout(req):
        raise httpx.ReadTimeout("simulated response loss")

    with httpx.Client(transport=httpx.MockTransport(timeout)) as client:
        dest = {"gitlab": ("https://gitlab.com/api/v4/projects/1/issues", {})}
        assert notify.run_once(client, dest)
        assert not notify.run_once(client, dest)
    with main.connect() as conn:
        row = conn.execute("SELECT * FROM notification_jobs").fetchone()
        assert row["status"] == "uncertain" and row["remote_id"] is None


@pytest.mark.parametrize(
    "service,token_var,path,operation,method",
    [
        (agent_api, "AGENT_API_TOKEN", "/internal/investigate", "investigate", "GET"),
        (operations, "OPS_API_TOKEN", "/internal/incidents", "process", "POST"),
    ],
)
def test_internal_service_failures(monkeypatch, service, token_var, path, operation, method):
    monkeypatch.setenv(token_var, "fixture")
    client = TestClient(service.app)
    assert client.get("/healthz").json() == {"status": "ok"}
    headers = {"Authorization": "Bearer fixture"}
    url = path + "/evt_test"
    for error, expected in [(ValueError("invalid"), 400), (KeyError("DATABASE_URL"), 503)]:

        def fail(*args, **kwargs):
            raise error

        monkeypatch.setattr(service, operation, fail)
        assert client.request(method, url, headers=headers).status_code == expected
    monkeypatch.setattr(service, operation, lambda *args, **kw: None)
    assert client.request(method, url, headers=headers).status_code == 404


def test_future_signature_and_body_limit(monkeypatch):
    secret = "whsec_fixture_only"
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", secret)
    client = TestClient(main.app)
    body = json.dumps({"livemode": False, "type": "charge.succeeded"})
    timestamp = int(time.time()) + 600
    digest = hmac.new(secret.encode(), f"{timestamp}.{body}".encode(), hashlib.sha256).hexdigest()
    assert (
        client.post(
            "/webhook", content=body, headers={"Stripe-Signature": f"t={timestamp},v1={digest}"}
        ).status_code
        == 400
    )
    assert client.post("/webhook", content=b"x" * (main.MAX_BODY + 1)).status_code == 413
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET")
    assert client.post("/webhook", content=body).status_code == 503
