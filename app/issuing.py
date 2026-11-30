"""Minimized v1 Issuing evidence; observational only, never authorize or mutate."""

import re
from collections import defaultdict

import httpx

EVENT_TYPES = {
    "issuing_authorization.created": "authorization",
    "issuing_authorization.updated": "authorization",
    "issuing_transaction.created": "transaction",
    "issuing_transaction.updated": "transaction",
}
MAX_EVENTS = 500


def object_id(value, prefix):
    if isinstance(value, str) and re.fullmatch(re.escape(prefix) + r"[A-Za-z0-9_]{1,128}", value):
        return value
    raise ValueError("invalid Issuing identifier")


def currency(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z]{3}", value):
        raise ValueError("invalid currency")
    return value


def amount(value):
    if type(value) is not int or abs(value) > 10**15:
        raise ValueError("invalid minor units")
    return value


def project(obj, kind):
    if (
        not isinstance(obj, dict)
        or obj.get("livemode") is not False
        or obj.get("object") != "issuing." + kind
    ):
        raise ValueError("invalid sandbox Issuing object")
    oid = object_id(obj.get("id"), "iauth_" if kind == "authorization" else "ipi_")
    row = {
        "object_id": oid,
        "object_kind": kind,
        "amount_minor": amount(obj.get("amount")),
        "currency": currency(obj.get("currency")),
        "merchant_amount_minor": amount(obj.get("merchant_amount")),
        "merchant_currency": currency(obj.get("merchant_currency")),
        "authorization_id": None,
        "status": None,
        "approved": None,
        "transaction_type": None,
    }
    if kind == "authorization":
        status = obj.get("status")
        if status not in ("pending", "closed", "reversed", "expired"):
            raise ValueError("unsupported authorization status")
        if type(obj.get("approved")) is not bool:
            raise ValueError("invalid approval flag")
        row.update(authorization_id=oid, status=status, approved=obj["approved"])
    else:
        auth = obj.get("authorization")
        if isinstance(auth, dict):
            auth = auth.get("id")
            if auth is None:
                raise ValueError("invalid expanded authorization")
        if auth is not None:
            auth = object_id(auth, "iauth_")
        tx_type = obj.get("type")
        if tx_type not in ("capture", "refund"):
            raise ValueError("unsupported transaction type")
        row.update(authorization_id=auth, transaction_type=tx_type)
    return row


def normalize(event):
    if not isinstance(event, dict) or event.get("livemode") is not False:
        raise ValueError("non-sandbox Issuing event")
    event_type = event.get("type")
    kind = EVENT_TYPES.get(event_type) if isinstance(event_type, str) else None
    if kind is None:
        raise ValueError("unsupported Issuing event")
    data = event.get("data")
    if not isinstance(data, dict):
        raise ValueError("invalid Issuing event data")
    created = event.get("created")
    if type(created) is not int or not 0 < created < 253402300799:
        raise ValueError("invalid timestamp")
    return {
        **project(data.get("object"), kind),
        "event_id": object_id(event.get("id"), "evt_"),
        "event_type": event_type,
        "created": created,
    }


def persist(conn, event):
    inserted = conn.execute(
        """
        INSERT INTO issuing_events(event_id,event_type,object_id,object_kind,
          authorization_id,stripe_created,amount_minor,currency,merchant_amount_minor,
          merchant_currency,status,approved,transaction_type)
        VALUES (%(event_id)s,%(event_type)s,%(object_id)s,%(object_kind)s,
          %(authorization_id)s,to_timestamp(%(created)s),%(amount_minor)s,%(currency)s,
          %(merchant_amount_minor)s,%(merchant_currency)s,%(status)s,%(approved)s,
          %(transaction_type)s)
        ON CONFLICT(event_id) DO NOTHING RETURNING event_id
        """,
        event,
    ).fetchone()
    conn.execute("INSERT INTO issuing_deliveries(event_id) VALUES (%s)", (event["event_id"],))
    return bool(inserted)


def retrieve(oid, key, client):
    kind = "authorization" if oid.startswith("iauth_") else "transaction"
    object_id(oid, "iauth_" if kind == "authorization" else "ipi_")
    if not key or not key.startswith("rk_test_"):
        raise ValueError("restricted sandbox Issuing read key required")
    response = client.get("https://api.stripe.com/v1/issuing/" + kind + "s/" + oid, auth=(key, ""))
    response.raise_for_status()
    row = project(response.json(), kind)
    if row["object_id"] != oid:
        raise ValueError("unexpected Issuing identifier")
    return row


def summarize(rows, truncated=False):
    """Deduplicate transaction objects, not merely event IDs; do not net holds."""
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["object_id"]].append(row)
    totals = {}
    conflicts = []
    authorization = None
    unlinked = []
    sign_anomalies = []
    fields = (
        "object_kind",
        "authorization_id",
        "amount_minor",
        "currency",
        "merchant_amount_minor",
        "merchant_currency",
        "status",
        "approved",
        "transaction_type",
    )
    transaction_count = 0
    for oid, snapshots in sorted(grouped.items()):
        latest = max(r["stripe_created"] for r in snapshots)
        current = [r for r in snapshots if r["stripe_created"] == latest]
        row = current[0]
        if any(tuple(r[k] for k in fields) != tuple(row[k] for k in fields) for r in current):
            conflicts.append(oid)
            continue
        if row["object_kind"] == "authorization":
            authorization = {
                "id": oid,
                "status": row["status"],
                "approved": row["approved"],
                "observed_hold_minor": row["amount_minor"],
                "currency": row["currency"],
            }
            continue
        transaction_count += 1
        if (row["transaction_type"] == "capture" and row["amount_minor"] > 0) or (
            row["transaction_type"] == "refund" and row["amount_minor"] < 0
        ):
            sign_anomalies.append(oid)
        if row["authorization_id"] is None:
            unlinked.append(oid)
        total = totals.setdefault(
            row["currency"], {"capture_signed_minor": 0, "refund_signed_minor": 0, "net_minor": 0}
        )
        total[row["transaction_type"] + "_signed_minor"] += row["amount_minor"]
        total["net_minor"] += row["amount_minor"]
    return {
        "provenance": "observed_sandbox_webhook_snapshots",
        "authorization": authorization,
        "unique_transactions": transaction_count,
        "observed_totals_by_currency": totals,
        "ambiguous_object_ids": conflicts,
        "unlinked_transaction_ids": unlinked,
        "sign_anomaly_ids": sign_anomalies,
        "truncated": truncated,
        "review_required": bool(
            conflicts or unlinked or sign_anomalies or truncated or authorization is None
        ),
        "limitations": "Observed snapshots only; not settlement balances or complete transaction history.",
    }


def history(conn, oid):
    if oid.startswith("iauth_"):
        object_id(oid, "iauth_")
    else:
        object_id(oid, "ipi_")
    conn.execute("SET TRANSACTION READ ONLY")
    conn.execute("SET LOCAL statement_timeout = '3000ms'")
    rows = conn.execute(
        """
        SELECT * FROM issuing_events WHERE authorization_id=%s OR object_id=%s
        ORDER BY stripe_created DESC,event_id DESC LIMIT %s
        """,
        (oid, oid, MAX_EVENTS + 1),
    ).fetchall()
    if not rows:
        return None
    return summarize(rows[:MAX_EVENTS], truncated=len(rows) > MAX_EVENTS)


def current_evidence(oid, key, client):
    try:
        return {"status": "retrieved", "object": retrieve(oid, key, client)}
    except (ValueError, httpx.HTTPError):
        return {"status": "unavailable", "object": None}
