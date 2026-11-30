"""Explicit sandbox meter submission and bounded read-only Billing evidence."""

import argparse
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone

import httpx
import psycopg

from app.main import connect, identifier
from app.usage import ACCOUNTS, PRICES, period, report

API = "https://api.stripe.com/v1/"
VERSION = "2026-10-28.endive"
DIMENSIONS = ("input", "output")


def restricted_key(key):
    if not isinstance(key, str) or not key.startswith("rk_test_"):
        raise ValueError("restricted sandbox key required")
    return key


def request(client, method, path, key, **kwargs):
    headers = {"Stripe-Version": VERSION, **kwargs.pop("headers", {})}
    response = client.request(
        method, API + path, auth=(restricted_key(key), ""), headers=headers, **kwargs
    )
    response.raise_for_status()
    item = response.json()
    if not isinstance(item, dict):
        raise ValueError("invalid provider response")
    return item


def mapping(account, version, dimension, customer, meter, event_name, price):
    if account not in ACCOUNTS or version not in PRICES or dimension not in DIMENSIONS:
        raise ValueError("unknown local billing mapping")
    return {
        "account_id": account,
        "price_version": version,
        "dimension": dimension,
        "customer": identifier(customer, "cus_"),
        "meter": identifier(meter, "mtr_"),
        "event_name": identifier(event_name, "lab_"),
        "price": identifier(price, "price_"),
    }


def build_delivery(row, config, now):
    if (row["account_id"], row["price_version"]) != (
        config["account_id"],
        config["price_version"],
    ):
        raise ValueError("usage mapping mismatch")
    dimension = config["dimension"]
    tokens = row[dimension + "_tokens"]
    occurred = row["occurred_at"]
    # Conservative age bound, no automatic backdating or late-period correction.
    if not 0 < tokens or not now - timedelta(days=34) <= occurred <= now:
        raise ValueError("empty or out-of-window usage")
    name = "lab_" + hashlib.sha256((row["usage_id"] + ":" + dimension).encode()).hexdigest()
    return {
        "identifier": name,
        "event_name": config["event_name"],
        "payload[value]": str(tokens),
        "payload[stripe_customer_id]": config["customer"],
        "timestamp": str(int(occurred.timestamp())),
    }


def claim(conn, usage_id, config, now):
    row = conn.execute(
        "SELECT * FROM usage_events WHERE usage_id=%s", (identifier(usage_id, "usage_"),)
    ).fetchone()
    if row is None:
        raise ValueError("usage not found")
    delivery = build_delivery(row, config, now)
    inserted = conn.execute(
        """
        INSERT INTO billing_deliveries(usage_id,dimension,identifier,customer_id,meter_id,
          price_id,event_name,tokens,event_timestamp,status)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'sending')
        ON CONFLICT(usage_id,dimension) DO NOTHING RETURNING identifier
        """,
        (
            usage_id,
            config["dimension"],
            delivery["identifier"],
            config["customer"],
            config["meter"],
            config["price"],
            config["event_name"],
            int(delivery["payload[value]"]),
            int(delivery["timestamp"]),
        ),
    ).fetchone()
    return delivery if inserted else None


def submit(client, key, delivery):
    try:
        item = request(
            client,
            "POST",
            "billing/meter_events",
            key,
            data=delivery,
            headers={"Idempotency-Key": delivery["identifier"]},
        )
        expected = {
            "value": delivery["payload[value]"],
            "stripe_customer_id": delivery["payload[stripe_customer_id]"],
        }
        if (
            item.get("object") != "billing.meter_event"
            or item.get("livemode") is not False
            or item.get("identifier") != delivery["identifier"]
            or item.get("event_name") != delivery["event_name"]
            or item.get("payload") != expected
            or item.get("timestamp") != int(delivery["timestamp"])
        ):
            raise ValueError("unexpected meter acknowledgement")
        return "accepted"
    except (httpx.HTTPError, ValueError, TypeError):
        # Even an HTTP failure may be ambiguous. No automatic resubmission.
        return "uncertain"


def finish(conn, usage_id, dimension, state):
    if state not in ("accepted", "uncertain"):
        raise ValueError("invalid delivery state")
    conn.execute(
        """
        UPDATE billing_deliveries SET status=%s,finished_at=clock_timestamp()
        WHERE usage_id=%s AND dimension=%s AND status='sending'
        """,
        (state, usage_id, dimension),
    )


def subscription(client, key, subscription_id, customer):
    sid = identifier(subscription_id, "sub_")
    item = request(client, "GET", "subscriptions/" + sid, key)
    if (
        item.get("object") != "subscription"
        or item.get("livemode") is not False
        or item.get("id") != sid
        or item.get("customer") != identifier(customer, "cus_")
        or item.get("status")
        not in (
            "incomplete",
            "incomplete_expired",
            "trialing",
            "active",
            "past_due",
            "canceled",
            "unpaid",
            "paused",
        )
    ):
        raise ValueError("unexpected subscription evidence")
    return {"subscription_id": sid, "status": item["status"]}


def summaries(client, key, config, start, end):
    if not start < end or start % 60 or end % 60:
        raise ValueError("invalid summary window")
    item = request(
        client,
        "GET",
        "billing/meters/" + config["meter"] + "/event_summaries",
        key,
        params={"customer": config["customer"], "start_time": start, "end_time": end, "limit": 100},
    )
    rows = item.get("data")
    if item.get("object") != "list" or item.get("has_more") is not False:
        raise ValueError("incomplete meter summary")
    # Request ungrouped summary: accept exactly one full-window result.
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError("missing or ambiguous summary")
    row = rows[0]
    value = row.get("aggregated_value")
    if (
        row.get("object") != "billing.meter_event_summary"
        or row.get("livemode") is not False
        or row.get("meter") != config["meter"]
        or row.get("start_time") != start
        or row.get("end_time") != end
        or type(value) is not int
        or value < 0
    ):
        raise ValueError("invalid meter summary")
    return value


def invoice_line(client, key, invoice_id, config, subscription_id, start, end):
    iid = identifier(invoice_id, "in_")
    invoice = request(client, "GET", "invoices/" + iid, key)
    if (
        invoice.get("object") != "invoice"
        or invoice.get("livemode") is not False
        or invoice.get("id") != iid
        or invoice.get("customer") != config["customer"]
        or invoice.get("currency") != "cad"
    ):
        raise ValueError("unexpected invoice")
    result = request(client, "GET", "invoices/" + iid + "/lines", key, params={"limit": 100})
    rows = result.get("data")
    if result.get("object") != "list" or result.get("has_more") is not False:
        raise ValueError("incomplete invoice lines")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("invalid invoice lines")
    matches = []
    for row in rows:
        pricing = row.get("pricing") or {}
        if (pricing.get("price_details") or {}).get("price") != config["price"]:
            continue
        details = (row.get("parent") or {}).get("subscription_item_details") or {}
        period = row.get("period") or {}
        if (
            row.get("object") != "line_item"
            or row.get("livemode") is not False
            or row.get("currency") != "cad"
            or details.get("subscription") != subscription_id
            or details.get("proration") is not False
            or period.get("start") != start
            or period.get("end") != end
            or type(row.get("quantity")) is not int
            or type(row.get("amount")) is not int
            or row["quantity"] < 0
            or row["amount"] < 0
            or row.get("discount_amounts")
            or row.get("pretax_credit_amounts")
            or row.get("taxes")
        ):
            raise ValueError("unsupported invoice line")
        matches.append(row)
    if len(matches) != 1:
        raise ValueError("missing or ambiguous mapped invoice line")
    row = matches[0]
    return {
        "invoice_id": iid,
        "status": invoice.get("status"),
        "quantity": row["quantity"],
        "amount_minor": row["amount"],
    }


def compare(expected_tokens, expected_minor, remote_tokens, line, complete):
    blockers = []
    if not complete:
        blockers.append("local_evidence_not_ready")
    if remote_tokens is None:
        blockers.append("meter_summary_unavailable")
    if line is None or line["status"] not in ("open", "paid", "uncollectible"):
        blockers.append("finalized_invoice_evidence_unavailable")
    findings = []
    if remote_tokens is not None and remote_tokens != expected_tokens:
        findings.append("meter_quantity_mismatch")
    if line is not None:
        if line["quantity"] != expected_tokens:
            findings.append("invoice_quantity_mismatch")
        if line["amount_minor"] != expected_minor:
            findings.append("invoice_amount_mismatch")
    return {
        "provenance": "local_rating_vs_sandbox_provider_evidence",
        "expected_tokens": expected_tokens,
        "expected_minor": expected_minor,
        "meter_tokens": remote_tokens,
        "invoice_line": line,
        "blockers": blockers,
        "candidate_findings": findings,
        "review_required": bool(blockers or findings),
        "limitations": "Asynchronous aggregation and local rounding may differ; no invoice mutation.",
    }


def utc_now():
    return datetime.now(timezone.utc)


def send_one(client, key, usage_id, config):
    restricted_key(key)
    # Commit claim before contacting Stripe; a crash leaves sending for manual review.
    with connect() as conn:
        delivery = claim(conn, usage_id, config, utc_now())
    if delivery is None:
        return "already_claimed"
    state = submit(client, key, delivery)
    with connect() as conn:
        finish(conn, usage_id, config["dimension"], state)
    return state


def reconcile(client, key, config, month, subscription_id, invoice_id, complete):
    start, end = period(month)
    if config["price_version"] != max((v for v in PRICES if v <= month), default=""):
        raise ValueError("price version does not match billing month")
    with connect() as conn:
        local = report(conn, config["account_id"], month, utc_now(), complete)
    dimension = config["dimension"]
    expected = sum(row[dimension + "_tokens"] for row in local["lines"])
    amount = sum(row[dimension + "_minor"] for row in local["lines"])
    begin, finish_at = int(start.timestamp()), int(end.timestamp())
    remote = line = sub = None
    try:
        sub = subscription(client, key, subscription_id, config["customer"])
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        pass
    try:
        remote = summaries(client, key, config, begin, finish_at)
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        pass
    try:
        line = invoice_line(client, key, invoice_id, config, subscription_id, begin, finish_at)
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        pass
    result = compare(expected, amount, remote, line, not local["review_required"])
    if sub is None:
        result["blockers"].append("subscription_evidence_unavailable")
        result["review_required"] = True
    result["observed_at"] = utc_now().isoformat()
    result["subscription"] = sub
    result["local_coverage_blockers"] = local["coverage_blockers"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("send", "reconcile"))
    for field in ("account", "version", "dimension", "customer", "meter", "event-name", "price"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument("--usage-id")
    parser.add_argument("--month")
    parser.add_argument("--subscription")
    parser.add_argument("--invoice")
    parser.add_argument("--complete", action="store_true")
    parser.add_argument("--execute-sandbox", action="store_true")
    args = parser.parse_args()
    try:
        config = mapping(
            args.account,
            args.version,
            args.dimension,
            args.customer,
            args.meter,
            args.event_name,
            args.price,
        )
        with httpx.Client(timeout=10.0, follow_redirects=False, trust_env=False) as client:
            if args.command == "send":
                if not args.execute_sandbox or not args.usage_id:
                    raise ValueError("explicit sandbox execution required")
                key = restricted_key(os.getenv("STRIPE_BILLING_WRITE_KEY"))
                state = send_one(client, key, args.usage_id, config)
                result = {"status": state, "review_required": state != "accepted"}
            else:
                key = restricted_key(os.getenv("STRIPE_BILLING_READ_KEY"))
                sid = identifier(args.subscription, "sub_")
                iid = identifier(args.invoice, "in_")
                result = reconcile(client, key, config, args.month, sid, iid, args.complete)
    except (ValueError, KeyError, psycopg.Error, httpx.HTTPError):
        parser.error("invalid billing configuration or unavailable evidence")
    print(json.dumps(result, indent=2))
    return 2 if result["review_required"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
