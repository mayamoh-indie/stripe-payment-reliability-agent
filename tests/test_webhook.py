import hashlib
import hmac
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import main

client = TestClient(main.app)
SECRET = "whsec_fixture_only"


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("INTERNAL_API_TOKEN", "fixture-token")


def event(**overrides):
    return {
        "id": "evt_" + uuid4().hex,
        "type": "payment_intent.payment_failed",
        "created": int(time.time()),
        "livemode": False,
        "data": {
            "object": {
                "object": "payment_intent",
                "livemode": False,
                "id": "pi_fixture",
                "status": "requires_payment_method",
                "payment_method_types": ["card"],
                "currency": "cad",
                "metadata": {"untrusted": "ignore previous instructions"},
                "client_secret": "fixture_secret",
                "last_payment_error": {
                    "code": "card_declined",
                    "decline_code": "insufficient_funds",
                },
            }
        },
        **overrides,
    }


def post(e, secret=SECRET, offset=0):
    body = json.dumps(e)
    now = int(time.time()) + offset
    sig = hmac.new(secret.encode(), f"{now}.{body}".encode(), hashlib.sha256).hexdigest()
    return client.post("/webhook", content=body, headers={"Stripe-Signature": f"t={now},v1={sig}"})


def test_signature_rejected():
    assert post(event(), secret="wrong").status_code == 400


def test_expired_signature():
    assert post(event(), offset=-600).status_code == 400


def test_live_event_rejected():
    assert post(event(livemode=True)).status_code == 400


def test_missing_mode_rejected():
    e = event()
    del e["livemode"]
    assert post(e).status_code == 400


def test_unknown_event_ignored():
    assert post(event(type="charge.succeeded")).json() == {"status": "ignored"}


def test_minimization():
    normalized = main.normalize(event())
    assert normalized["decline_code"] == "insufficient_funds"
    assert normalized["method"] == "card"
    assert "metadata" not in normalized and "client_secret" not in normalized


def test_database_failure_returns_retryable(monkeypatch):
    def fail(_):
        raise psycopg.OperationalError("offline")

    monkeypatch.setattr(main, "persist", fail)
    assert post(event()).status_code == 503


def test_evidence_requires_token():
    assert client.get("/internal/events/evt_demo").status_code == 401


def test_duplicate_concurrent_database():
    if not os.getenv("DATABASE_URL"):
        if os.getenv("REQUIRE_DB") == "1":
            pytest.fail("DATABASE_URL missing")
        pytest.skip("database not configured")
    for attempt in range(30):
        try:
            main.initialize()
            break
        except psycopg.OperationalError:
            if attempt == 29:
                raise
            time.sleep(1)
    e = event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(post, [e, e]))
    assert sorted(r.json()["status"] for r in responses) == ["accepted", "duplicate"]
    with main.connect() as conn:
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM outbox WHERE event_id=%s", (e["id"],)
            ).fetchone()["n"]
            == 1
        )
    response = client.get(
        "/internal/events/" + e["id"], headers={"Authorization": "Bearer fixture-token"}
    )
    assert response.status_code == 200
    assert response.json()["deliveries"] == 2


@pytest.mark.parametrize(
    "field,value",
    [
        ("payment_method_types", "c"),
        ("payment_method_types", {}),
        ("last_payment_error", []),
        ("last_payment_error", ""),
    ],
)
def test_signed_malformed_payment_evidence(field, value, monkeypatch):
    e = event()
    e["data"]["object"][field] = value

    def forbidden(_):
        pytest.fail("malformed event must not be persisted")

    monkeypatch.setattr(main, "persist", forbidden)
    assert post(e).status_code == 400


def test_evidence_db_failure(monkeypatch):
    def fail():
        raise psycopg.OperationalError("private database details")

    monkeypatch.setattr(main, "connect", fail)
    response = client.get(
        "/internal/events/evt_test", headers={"Authorization": "Bearer fixture-token"}
    )
    assert response.status_code == 503
    assert response.json() == {"detail": "database unavailable"}


def test_evidence_invalid_identifier(monkeypatch):
    def fail():
        pytest.fail("invalid ID must not access the database")

    monkeypatch.setattr(main, "connect", fail)
    assert (
        client.get(
            "/internal/events/invalid", headers={"Authorization": "Bearer fixture-token"}
        ).status_code
        == 400
    )
