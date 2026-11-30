"""Issuing snapshot, API boundary and signed database integration tests."""

import hashlib
import hmac
import json
import time
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st

from app import issuing, main


def obj(kind="authorization", **updates):
    body = {
        "id": "iauth_lab" if kind == "authorization" else "ipi_lab",
        "object": "issuing." + kind,
        "livemode": False,
        "amount": 1000 if kind == "authorization" else -1000,
        "currency": "usd",
        "merchant_amount": 1000 if kind == "authorization" else -1000,
        "merchant_currency": "usd",
        "card": {"number": "sensitive synthetic card number"},
        "cardholder": {"name": "sensitive synthetic name"},
        "metadata": {"secret": "not persisted"},
    }
    if kind == "authorization":
        body.update(approved=True, status="pending")
    else:
        body.update(authorization="iauth_lab", type="capture")
    body.update(updates)
    return body


def event(kind="authorization", eid="evt_lab", created=1700000000, **updates):
    return {
        "id": eid,
        "livemode": False,
        "type": "issuing_" + kind + ".created",
        "created": created,
        "data": {"object": obj(kind, **updates)},
    }


def row(kind="transaction", created=1700000000, **updates):
    return {**issuing.project(obj(kind, **updates), kind), "stripe_created": created}


@pytest.mark.parametrize(
    "changes",
    [
        {"livemode": True},
        {"object": "payment_intent"},
        {"id": "pi_wrong"},
        {"amount": True},
        {"merchant_amount": 1.2},
        {"amount": 10**16},
        {"currency": "USD"},
        {"status": "unknown"},
        {"approved": 1},
    ],
)
def test_invalid_authorization(changes):
    with pytest.raises(ValueError):
        issuing.project(obj(**changes), "authorization")


@pytest.mark.parametrize(
    "changes", [{"authorization": {}}, {"authorization": "pi_wrong"}, {"type": "unknown"}]
)
def test_invalid_transaction(changes):
    with pytest.raises(ValueError):
        issuing.project(obj("transaction", **changes), "transaction")


@pytest.mark.parametrize(
    "changes",
    [
        {"livemode": True},
        {"type": "issuing_authorization.request"},
        {"type": []},
        {"data": []},
        {"created": False},
    ],
)
def test_invalid_event(changes):
    with pytest.raises(ValueError):
        issuing.normalize({**event(), **changes})


def test_projection_and_expanded_auth():
    projection = issuing.normalize(event("transaction", authorization={"id": "iauth_lab"}))
    assert projection["authorization_id"] == "iauth_lab"
    assert projection["amount_minor"] == -1000
    assert not {"card", "cardholder", "metadata"} & projection.keys()


def test_multiple_captures_refund_and_duplicate_snapshots():
    rows = [
        row("authorization", amount=0, status="closed"),
        row(id="ipi_first", amount=-600),
        row(id="ipi_first", amount=-600, created=1700000001),
        row(id="ipi_second", amount=-500),
        row(id="ipi_refund", amount=100, type="refund"),
        row(id="ipi_eur", amount=-200, currency="eur"),
    ]
    report = issuing.summarize(rows)
    assert report["unique_transactions"] == 4
    assert report["authorization"]["observed_hold_minor"] == 0
    assert report["observed_totals_by_currency"]["usd"] == {
        "capture_signed_minor": -1100,
        "refund_signed_minor": 100,
        "net_minor": -1000,
    }
    assert report["observed_totals_by_currency"]["eur"]["net_minor"] == -200
    assert not report["review_required"]


def test_conflicts_and_truncation_flagged():
    rows = [
        row("authorization"),
        row(id="ipi_conflict", amount=-100),
        row(id="ipi_conflict", amount=-200),
        row(id="ipi_unlinked", authorization=None, amount=-300),
        row(id="ipi_wrong_sign", amount=100),
    ]
    report = issuing.summarize(rows, truncated=True)
    assert report["ambiguous_object_ids"] == ["ipi_conflict"]
    assert report["unlinked_transaction_ids"] == ["ipi_unlinked"]
    assert report["sign_anomaly_ids"] == ["ipi_wrong_sign"]
    assert report["truncated"] and report["review_required"]
    assert report["unique_transactions"] == 2
    assert report["observed_totals_by_currency"]["usd"]["net_minor"] == -200


@given(st.lists(st.integers(min_value=1, max_value=10000), max_size=20))
def test_distinct_transaction_sum_independent_of_replay(amounts):
    rows = [row("authorization")]
    for i, value in enumerate(amounts):
        txn = row(id=f"ipi_{i}", amount=-value)
        rows.extend([txn, txn])
    report = issuing.summarize(list(reversed(rows)))
    assert report["unique_transactions"] == len(amounts)
    assert report["observed_totals_by_currency"].get("usd", {}).get("net_minor", 0) == -sum(amounts)


@pytest.mark.parametrize("kind", ["authorization", "transaction"])
def test_read_only_provider(kind):
    oid = obj(kind)["id"]

    def response(req):
        assert req.method == "GET"
        assert str(req.url) == f"https://api.stripe.com/v1/issuing/{kind}s/{oid}"
        return httpx.Response(200, json=obj(kind))

    with httpx.Client(transport=httpx.MockTransport(response)) as client:
        result = issuing.current_evidence(oid, "rk_test_fixture", client)
        assert result["status"] == "retrieved"
        assert result["object"]["object_id"] == oid


@pytest.mark.parametrize("key", ["sk_live_fixture", "sk_test_fixture", None])
def test_restricted_key_guard(key):
    def forbidden(req):
        pytest.fail("no request allowed")

    with httpx.Client(transport=httpx.MockTransport(forbidden)) as client:
        assert issuing.current_evidence("iauth_lab", key, client)["status"] == "unavailable"


def test_wrong_provider_id_and_unavailable():
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=obj(id="iauth_other")))
    ) as client:
        assert issuing.current_evidence("iauth_lab", "rk_test_fixture", client)["status"] == (
            "unavailable"
        )
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(503))) as client:
        assert issuing.current_evidence("iauth_lab", "rk_test_fixture", client)["status"] == (
            "unavailable"
        )


def post(client, payload, secret):
    body = json.dumps(payload)
    ts = int(time.time())
    digest = hmac.new(secret.encode(), f"{ts}.{body}".encode(), hashlib.sha256).hexdigest()
    return client.post(
        "/webhook", content=body, headers={"Stripe-Signature": f"t={ts},v1={digest}"}
    )


def test_signed_issuing_lifecycle(isolated_db, monkeypatch):
    secret = "whsec_issuing_fixture"
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("INTERNAL_API_TOKEN", "fixture")
    auth = "iauth_" + uuid4().hex
    client = TestClient(main.app)
    payload = event(id=auth)
    assert post(client, payload, secret).json() == {"status": "accepted"}
    assert post(client, payload, secret).json() == {"status": "duplicate"}
    txn = event("transaction", eid="evt_txn", authorization=auth, amount=-400)
    assert post(client, txn, secret).json() == {"status": "accepted"}
    synchronous = {**payload, "type": "issuing_authorization.request"}
    assert post(client, synchronous, secret).status_code == 400
    url = "/internal/issuing/" + auth
    headers = {"Authorization": "Bearer fixture"}
    assert client.get(url).status_code == 401
    report = client.get(url, headers=headers).json()
    assert report["unique_transactions"] == 1
    assert report["observed_totals_by_currency"]["usd"]["net_minor"] == -400
    assert client.get("/internal/issuing/iauth_missing", headers=headers).status_code == 404
    assert client.get("/internal/issuing/bad", headers=headers).status_code == 400
    with main.connect() as conn:
        assert conn.execute("SELECT count(*) AS n FROM issuing_events").fetchone()["n"] == 2
        assert conn.execute("SELECT count(*) AS n FROM issuing_deliveries").fetchone()["n"] == 3
        assert conn.execute("SELECT count(*) AS n FROM payment_events").fetchone()["n"] == 0
        assert conn.execute("SELECT count(*) AS n FROM outbox").fetchone()["n"] == 0
    monkeypatch.delenv("DATABASE_URL")
    assert client.get(url, headers=headers).status_code == 503
