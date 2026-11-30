import os
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest

from app import main, simulate, worker
from app.diagnosis import classify


def test_known_decline():
    assert (
        classify(
            {"event_type": "payment_intent.payment_failed", "decline_code": "insufficient_funds"}
        )[0]
        == "customer_decline"
    )


def test_unknown_decline_abstains():
    assert classify({"event_type": "payment_intent.payment_failed"})[0] == "payment_failure_unknown"


def test_async_waits():
    assert classify({"event_type": "payment_intent.processing"})[0] == "pending_async"


def test_live_key_guard():
    with patch("stripe.PaymentIntent.create") as create:
        with pytest.raises(ValueError):
            simulate.simulate("success", "abc", "sk_live_fixture")
        create.assert_not_called()


def test_simulator_same_key():
    with patch("stripe.PaymentIntent.create") as create:
        create.return_value.get.return_value = False
        create.return_value.status = "succeeded"
        create.return_value.id = "pi_fixture"
        simulate.simulate("success", "abc", "sk_test_fixture")
        simulate.simulate("success", "abc", "sk_test_fixture")
        assert create.call_args_list[0] == create.call_args_list[1]
        assert create.call_args.kwargs["idempotency_key"] == "reliability-success-abc"


def test_dispatch_retry_and_ack():
    if not os.getenv("DATABASE_URL"):
        if os.getenv("REQUIRE_DB") == "1":
            pytest.fail("database required")
        pytest.skip("database not configured")
    import time

    import psycopg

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
            "decline_code": "insufficient_funds",
            "error_code": "card_declined",
        }
    )
    # Isolate this fixture from any queued events created by other tests.
    with main.connect() as conn:
        conn.execute(
            "UPDATE outbox SET next_attempt_at=now()+interval '1 hour' WHERE event_id<>%s AND dispatched_at IS NULL",
            (eid,),
        )
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(503))) as client:
        assert worker.dispatch_once(client, "http://n8n.local/webhook", "test")
    with main.connect() as conn:
        row = conn.execute("SELECT * FROM outbox WHERE event_id=%s", (eid,)).fetchone()
        assert row["attempts"] == 1 and row["dispatched_at"] is None
        conn.execute("UPDATE outbox SET next_attempt_at=now() WHERE event_id=%s", (eid,))

    def ack(req):
        assert req.headers["authorization"] == "Bearer test"
        assert req.headers["idempotency-key"] == eid
        return httpx.Response(200, json={"event_id": eid, "accepted": True})

    with httpx.Client(transport=httpx.MockTransport(ack)) as client:
        assert worker.dispatch_once(client, "http://n8n.local/webhook", "test")
    with main.connect() as conn:
        row = conn.execute("SELECT * FROM outbox WHERE event_id=%s", (eid,)).fetchone()
        assert row["attempts"] == 2 and row["dispatched_at"] is not None
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM assessments WHERE event_id=%s", (eid,)
            ).fetchone()["n"]
            == 1
        )
