"""Provider contract and operator CLI tests. No real network or credentials."""

import json
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
import stripe
from fastapi.testclient import TestClient

from app import acss, diagnosis, investigate, main, notify, orders, partner_reconcile, simulate

ROOT = Path(__file__).resolve().parents[1]
BASE_PAYMENT = {
    "id": "pi_test",
    "object": "payment_intent",
    "livemode": False,
    "status": "succeeded",
    "currency": "cad",
    "amount": 1000,
    "amount_received": 1000,
}


@pytest.mark.parametrize(
    "changes",
    [
        {"livemode": True},
        {"id": "pi_other"},
        {"object": "charge"},
        {"status": "unknown"},
        {"status": []},
        {"last_payment_error": []},
    ],
)
def test_stripe_invalid_evidence(changes):
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={**BASE_PAYMENT, **changes})
        )
    ) as client:
        with pytest.raises(ValueError):
            investigate.retrieve("pi_test", "rk_test_fixture", client)


@pytest.mark.parametrize(
    "review,enabled,configured,decision,expected,escalate",
    [
        (False, True, True, "escalate", None, False),
        (True, False, True, "escalate", "disabled", False),
        (True, True, False, "escalate", "not_configured", False),
        (True, True, True, "agree", "agree", False),
        (True, True, True, "escalate", "escalate", True),
        (True, True, True, None, "unavailable", True),
    ],
)
def test_model_review_policy(
    monkeypatch, review, enabled, configured, decision, expected, escalate
):
    evidence = {
        "event": {
            "event_id": "evt_test",
            "payment_id": "pi_test",
            "event_type": "payment_intent.succeeded",
            "status": "succeeded",
        },
        "history": [],
        "deliveries": 1,
    }
    monkeypatch.setattr(investigate, "history", lambda event_id: evidence)
    monkeypatch.setattr(investigate, "retrieve", lambda *args: BASE_PAYMENT)
    monkeypatch.setenv("ENABLE_AI_REVIEW", "1" if enabled else "0")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture" if configured else "")
    monkeypatch.setenv("OPENAI_MODEL", "fixture" if configured else "")

    def model(*args):
        if decision is None:
            raise httpx.ReadTimeout("provider unavailable")
        return decision

    mock = Mock(side_effect=model)
    monkeypatch.setattr(investigate, "model_review", mock)
    report = investigate.investigate("evt_test", review)
    assert report.get("ai_review") == expected
    assert report["escalation_required"] is escalate
    assert report["classification"] == "success"
    assert mock.call_count == int(review and enabled and configured)


def test_stripe_timeout_requires_escalation(monkeypatch):
    monkeypatch.setattr(
        investigate,
        "history",
        lambda eid: {
            "event": {
                "event_id": eid,
                "payment_id": "pi_test",
                "event_type": "payment_intent.succeeded",
                "status": "succeeded",
            },
            "history": [],
            "deliveries": 1,
        },
    )

    def timeout(*args):
        raise httpx.ReadTimeout("fixture")

    monkeypatch.setattr(investigate, "retrieve", timeout)
    report = investigate.investigate("evt_test")
    assert report["classification"] == "unknown" and report["escalation_required"]


@pytest.mark.parametrize(
    "body",
    [
        {"status": "incomplete"},
        {"status": "completed", "output": []},
        [],
    ],
)
def test_model_rejects_incomplete_response(body):
    report = {
        "current_state": None,
        "classification": "unknown",
        "missing_evidence": True,
        "duplicate_deliveries_observed": 0,
    }
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body))
    ) as client:
        with pytest.raises(ValueError):
            investigate.model_review(report, client, "fixture", "fixture")


@pytest.mark.parametrize(
    "event_type,expected",
    [
        ("payment_intent.succeeded", "payment_success_observed"),
        ("payment_intent.created", "lifecycle_observation"),
    ],
)
def test_event_classification(event_type, expected):
    assert diagnosis.classify({"event_type": event_type})[0] == expected


def test_health_without_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert TestClient(main.app).get("/healthz").status_code == 503


@pytest.mark.parametrize("scenario", ["success", "decline"])
def test_card_cli_outcome(monkeypatch, capsys, scenario):
    monkeypatch.setenv("STRIPE_SANDBOX_KEY", "sk_test_fixture")
    monkeypatch.setattr(
        sys, "argv", ["simulate", scenario, "--run-id", "case1", "--execute-sandbox"]
    )
    mock = Mock()
    if scenario == "success":
        mock.return_value = stripe.PaymentIntent.construct_from(
            {"id": "pi_test", "livemode": False, "status": "succeeded"}, "sk_test_fixture"
        )
    else:
        error = stripe.CardError(
            "fixture decline",
            param=None,
            code="card_declined",
            json_body={"error": {"code": "card_declined", "decline_code": "insufficient_funds"}},
        )
        mock.side_effect = error
    monkeypatch.setattr(stripe.PaymentIntent, "create", mock)
    assert simulate.main() == 0
    assert json.loads(capsys.readouterr().out)["scenario"] == scenario
    assert mock.call_args.kwargs["api_key"] == "sk_test_fixture"
    assert mock.call_args.kwargs["stripe_version"] == "2026-09-30.endive"
    assert mock.call_args.kwargs["automatic_payment_methods"] == {
        "enabled": True,
        "allow_redirects": "never",
    }
    assert "payment_method_types" not in mock.call_args.kwargs


@pytest.mark.parametrize(
    "module,argv",
    [(simulate, ["success"]), (acss, ["--payment-method-configuration", "pmc_fixture"])],
)
def test_cli_live_key_rejected_before_network(monkeypatch, capsys, module, argv):
    monkeypatch.setenv("STRIPE_SANDBOX_KEY", "sk_live_fixture")
    monkeypatch.setattr(sys, "argv", ["app", *argv, "--run-id", "case1", "--execute-sandbox"])
    mock = Mock(side_effect=AssertionError("network forbidden"))
    monkeypatch.setattr(stripe.PaymentIntent, "create", mock)
    monkeypatch.setattr(stripe.checkout.Session, "create", mock)
    assert module.main() == 1
    assert "sk_live_fixture" not in capsys.readouterr().err
    mock.assert_not_called()


def test_acss_cli_output(monkeypatch, capsys):
    monkeypatch.setenv("STRIPE_SANDBOX_KEY", "sk_test_fixture")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "acss",
            "--run-id",
            "case1",
            "--payment-method-configuration",
            "pmc_fixture",
            "--execute-sandbox",
        ],
    )
    session = stripe.checkout.Session.construct_from(
        {
            "id": "cs_test_fixture",
            "livemode": False,
            "url": "https://checkout.stripe.com/fixture",
            "payment_method_types": ["acss_debit"],
        },
        "sk_test_fixture",
    )
    create = Mock(return_value=session)
    monkeypatch.setattr(stripe.checkout.Session, "create", create)
    assert acss.main() == 0
    assert json.loads(capsys.readouterr().out)["session_id"] == "cs_test_fixture"
    assert create.call_args.kwargs["payment_method_configuration"] == "pmc_fixture"
    assert create.call_args.kwargs["stripe_version"] == "2026-09-30.endive"
    assert "payment_method_types" not in create.call_args.kwargs


@pytest.mark.parametrize("module", [simulate, acss])
def test_simulation_rejects_live_response(monkeypatch, module):
    mock = Mock(return_value={"livemode": True})
    monkeypatch.setattr(stripe.PaymentIntent, "create", mock)
    monkeypatch.setattr(stripe.checkout.Session, "create", mock)
    with pytest.raises(RuntimeError):
        if module is simulate:
            simulate.simulate("success", "run1", "sk_test_fixture")
        else:
            acss.create_checkout("run1", "sk_test_fixture", "pmc_fixture")


def test_notification_channel_configuration(monkeypatch):
    monkeypatch.setenv("ENABLE_DISCORD", "1")
    monkeypatch.setenv("ENABLE_GITLAB", "1")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/123/fixture")
    monkeypatch.setenv("GITLAB_PROJECT_ID", "123")
    monkeypatch.setenv("GITLAB_INCIDENT_TOKEN", "fixture")
    destinations = notify.config()
    assert set(destinations) == {"discord", "gitlab"}
    assert destinations["gitlab"][0].endswith("/123/issues")
    monkeypatch.setenv("GITLAB_PROJECT_ID", "../123")
    with pytest.raises(ValueError):
        notify.config()


def test_partner_byte_limit_and_cli(tmp_path, monkeypatch, capsys):
    feed = ROOT / "examples/partner/internal.csv"
    other = ROOT / "examples/partner/partner.csv"
    monkeypatch.setattr(sys, "argv", ["reconcile", str(feed), str(other)])
    assert partner_reconcile.main() == 2
    assert json.loads(capsys.readouterr().out)["discrepancy_ids"] == 4
    monkeypatch.setattr(sys, "argv", ["reconcile", str(feed), str(feed)])
    assert partner_reconcile.main() == 0
    monkeypatch.setattr(partner_reconcile, "MAX_BYTES", 5)
    bad = tmp_path / "bad.csv"
    bad.write_bytes(b"123456")
    with pytest.raises(ValueError, match="byte limit"):
        partner_reconcile.load(bad)


@pytest.mark.parametrize(
    "order_id,currency,status",
    [("bad", "cad", "pending"), ("ord_test", "bad", "pending"), ("ord_test", "cad", "bad")],
)
def test_invalid_order_fields(order_id, currency, status):
    with pytest.raises(ValueError):
        orders.validate_order(order_id, "pi_test", 100, currency, status)


@pytest.mark.parametrize("methods", [None, [], ["card"], ["card", "acss_debit"]])
def test_acss_rejects_unexpected_resolved_methods(monkeypatch, methods):
    create = Mock(return_value={"livemode": False, "payment_method_types": methods})
    monkeypatch.setattr(stripe.checkout.Session, "create", create)
    with pytest.raises(RuntimeError, match="ACSS only"):
        acss.create_checkout("run1", "sk_test_fixture", "pmc_fixture")


def test_acss_requires_configuration_before_request(monkeypatch):
    create = Mock(side_effect=AssertionError("unexpected network request"))
    monkeypatch.setattr(stripe.checkout.Session, "create", create)
    with pytest.raises(ValueError, match="configuration"):
        acss.create_checkout("run1", "sk_test_fixture", "")
    create.assert_not_called()
