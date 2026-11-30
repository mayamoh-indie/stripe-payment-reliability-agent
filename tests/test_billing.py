"""Credential-free billing provider contracts and durable delivery tests."""

import sys
from datetime import timedelta
from urllib.parse import parse_qs

import httpx
import pytest

from app import billing, main, usage


def config(**changes):
    return billing.mapping(
        **{
            "account": "acct_demo_standard",
            "version": "2026-01",
            "dimension": "input",
            "customer": "cus_demo",
            "meter": "mtr_demo",
            "event_name": "lab_input",
            "price": "price_demo",
            **changes,
        }
    )


def usage_event():
    return {
        "source": "synthetic_ai_usage",
        "usage_id": "usage_billing",
        "account_id": "acct_demo_standard",
        "occurred_at": (billing.utc_now() - timedelta(minutes=5)).isoformat(),
        "input_tokens": 1000000,
        "output_tokens": 500000,
    }


def response_for_meter(request):
    fields = {key: val[0] for key, val in parse_qs(request.content.decode()).items()}
    assert request.method == "POST"
    assert request.headers["stripe-version"] == billing.VERSION
    assert request.headers["idempotency-key"] == fields["identifier"]
    return httpx.Response(
        200,
        json={
            "object": "billing.meter_event",
            "livemode": False,
            "identifier": fields["identifier"],
            "event_name": fields["event_name"],
            "payload": {
                "value": fields["payload[value]"],
                "stripe_customer_id": fields["payload[stripe_customer_id]"],
            },
            "timestamp": int(fields["timestamp"]),
        },
    )


@pytest.mark.parametrize("key", [None, "sk_test_fixture", "rk_live_fixture"])
def test_restricted_key(key):
    with pytest.raises(ValueError):
        billing.restricted_key(key)


@pytest.mark.parametrize("changes", [{"dimension": "other"}, {"meter": "bad"}, {"version": "x"}])
def test_mapping_guard(changes):
    with pytest.raises(ValueError):
        config(**changes)


def test_build_delivery_guards():
    now = billing.utc_now()
    row = usage.normalize(usage_event(), now)
    cfg = config(version=row["price_version"])
    delivery = billing.build_delivery(row, cfg, now)
    assert len(delivery["identifier"]) <= 100
    assert delivery["payload[value]"] == "1000000"
    assert billing.build_delivery(row, cfg, now) == delivery
    with pytest.raises(ValueError):
        billing.build_delivery({**row, "input_tokens": 0}, cfg, now)
    with pytest.raises(ValueError):
        billing.build_delivery(row, cfg, now + timedelta(days=35))
    with pytest.raises(ValueError):
        billing.build_delivery(row, {**cfg, "account_id": "acct_demo_pro"}, now)


def test_claim_and_send_once(isolated_db):
    event = usage_event()
    row = usage.normalize(event, billing.utc_now())
    cfg = config(version=row["price_version"])
    with main.connect() as conn:
        usage.ingest(conn, event)
    calls = []

    def handler(req):
        calls.append(req)
        return response_for_meter(req)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert billing.send_one(client, "rk_test_fixture", event["usage_id"], cfg) == "accepted"
        assert billing.send_one(client, "rk_test_fixture", event["usage_id"], cfg) == (
            "already_claimed"
        )
    assert len(calls) == 1
    with main.connect() as conn:
        saved = conn.execute("SELECT * FROM billing_deliveries").fetchone()
        assert saved["status"] == "accepted"
        assert saved["tokens"] == 1000000
        with pytest.raises(ValueError):
            billing.claim(conn, "usage_missing", cfg, billing.utc_now())
        with pytest.raises(ValueError):
            billing.finish(conn, event["usage_id"], "input", "bad")


def test_uncertain_delivery_never_replayed(isolated_db):
    event = usage_event()
    row = usage.normalize(event, billing.utc_now())
    cfg = config(version=row["price_version"])
    with main.connect() as conn:
        usage.ingest(conn, event)

    def lost(req):
        raise httpx.ReadTimeout("fixture")

    with httpx.Client(transport=httpx.MockTransport(lost)) as client:
        assert billing.send_one(client, "rk_test_fixture", event["usage_id"], cfg) == "uncertain"
        assert billing.send_one(client, "rk_test_fixture", event["usage_id"], cfg) == (
            "already_claimed"
        )
    with main.connect() as conn:
        assert conn.execute("SELECT status FROM billing_deliveries").fetchone()["status"] == (
            "uncertain"
        )


def test_invalid_meter_ack():
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"livemode": True}))
    ) as client:
        row = usage.normalize(usage_event(), billing.utc_now())
        delivery = billing.build_delivery(
            row, config(version=row["price_version"]), billing.utc_now()
        )
        assert billing.submit(client, "rk_test_fixture", delivery) == "uncertain"


def invoice_fixture(**changes):
    return {
        "object": "line_item",
        "livemode": False,
        "currency": "cad",
        "pricing": {"price_details": {"price": "price_demo"}},
        "parent": {"subscription_item_details": {"subscription": "sub_demo", "proration": False}},
        "period": {"start": 60, "end": 120},
        "quantity": 1000000,
        "amount": 200,
        **changes,
    }


def provider(req, line=None, more=False):
    path = req.url.path
    assert req.method == "GET"
    if path.endswith("/subscriptions/sub_demo"):
        return httpx.Response(
            200,
            json={
                "object": "subscription",
                "livemode": False,
                "id": "sub_demo",
                "customer": "cus_demo",
                "status": "active",
            },
        )
    if path.endswith("/event_summaries"):
        return httpx.Response(
            200,
            json={
                "object": "list",
                "has_more": more,
                "data": [
                    {
                        "object": "billing.meter_event_summary",
                        "livemode": False,
                        "meter": "mtr_demo",
                        "start_time": 60,
                        "end_time": 120,
                        "aggregated_value": 1000000,
                    }
                ],
            },
        )
    if path.endswith("/lines"):
        return httpx.Response(
            200, json={"object": "list", "has_more": more, "data": [line or invoice_fixture()]}
        )
    return httpx.Response(
        200,
        json={
            "object": "invoice",
            "livemode": False,
            "id": "in_demo",
            "customer": "cus_demo",
            "currency": "cad",
            "status": "paid",
        },
    )


def test_provider_evidence():
    with httpx.Client(transport=httpx.MockTransport(provider)) as client:
        sub = billing.subscription(client, "rk_test_fixture", "sub_demo", "cus_demo")
        assert sub["status"] == "active"
        qty = billing.summaries(client, "rk_test_fixture", config(), 60, 120)
        line = billing.invoice_line(
            client, "rk_test_fixture", "in_demo", config(), "sub_demo", 60, 120
        )
    assert not billing.compare(1000000, 200, qty, line, True)["review_required"]
    result = billing.compare(1000001, 201, qty, line, False)
    assert len(result["candidate_findings"]) == 3
    assert result["blockers"] == ["local_evidence_not_ready"]
    assert billing.compare(0, 0, None, None, True)["review_required"]


def test_truncated_and_unsupported_evidence():
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: provider(req, more=True))
    ) as client:
        with pytest.raises(ValueError):
            billing.summaries(client, "rk_test_fixture", config(), 60, 120)
        with pytest.raises(ValueError):
            billing.invoice_line(
                client, "rk_test_fixture", "in_demo", config(), "sub_demo", 60, 120
            )
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda req: provider(req, invoice_fixture(discount_amounts=[1]))
        )
    ) as client:
        with pytest.raises(ValueError):
            billing.invoice_line(
                client, "rk_test_fixture", "in_demo", config(), "sub_demo", 60, 120
            )
        with pytest.raises(ValueError):
            billing.summaries(client, "rk_test_fixture", config(), 61, 120)


def test_reconcile_unavailable(isolated_db):
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as client:
        result = billing.reconcile(
            client, "rk_test_fixture", config(), "2026-11", "sub_demo", "in_demo", True
        )
    assert "subscription_evidence_unavailable" in result["blockers"]
    assert result["review_required"]


def test_cli_requires_explicit_execution(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "billing",
            "send",
            "--account",
            "acct_demo_standard",
            "--version",
            "2026-01",
            "--dimension",
            "input",
            "--customer",
            "cus_demo",
            "--meter",
            "mtr_demo",
            "--event-name",
            "lab_input",
            "--price",
            "price_demo",
            "--usage-id",
            "usage_fixture",
        ],
    )
    with pytest.raises(SystemExit) as exc:
        billing.main()
    assert exc.value.code == 2
