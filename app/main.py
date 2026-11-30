"""Sandbox-only webhook ingestion. No payment mutations or LLM calls."""

import hmac
import json
import os
import re
import time
from pathlib import Path
from typing import LiteralString, cast

import psycopg
import stripe
from fastapi import FastAPI, HTTPException, Request
from psycopg.rows import DictRow, dict_row
from starlette.concurrency import run_in_threadpool

from app import issuing

app = FastAPI(title="Payment Integration Reliability Lab")
MAX_BODY = 256 * 1024
EVENT_TYPES = {
    "payment_intent.created",
    "payment_intent.succeeded",
    "payment_intent.payment_failed",
    "payment_intent.processing",
    "payment_intent.canceled",
    "payment_intent.requires_action",
    "payment_intent.amount_capturable_updated",
}
SCHEMA = Path(__file__).resolve().parents[1] / "sql" / "schema.sql"


def connect() -> psycopg.Connection[DictRow]:
    return psycopg.Connection[DictRow].connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=5
    )


def initialize() -> None:
    with connect() as conn:
        # Static, repository-owned DDL only; never use a request-controlled SQL path.
        conn.execute(cast(LiteralString, SCHEMA.read_text()))


def identifier(value: object, prefix: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        re.escape(prefix) + r"[A-Za-z0-9_]{1,128}", value
    ):
        raise ValueError("invalid identifier")
    return value


def safe_code(value: object) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[a-z0-9_]{1,80}", value) else None


def normalize(event):
    if not isinstance(event, dict) or event.get("livemode") is not False:
        raise ValueError("non-sandbox event")
    kind = event.get("type")
    if not isinstance(kind, str):
        raise ValueError("invalid event type")
    if kind not in EVENT_TYPES:
        return None
    data = event.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("object"), dict):
        raise ValueError("invalid payment data")
    obj = data["object"]
    if obj.get("object") != "payment_intent" or obj.get("livemode") is not False:
        raise ValueError("unexpected payment object")
    error = obj.get("last_payment_error")
    methods = obj.get("payment_method_types")
    if error is None:
        error = {}
    if methods is None:
        methods = []
    if not isinstance(error, dict) or not isinstance(methods, list):
        raise ValueError("invalid payment evidence")
    method_obj = error.get("payment_method") or {}
    method = safe_code(method_obj.get("type")) if isinstance(method_obj, dict) else None
    if not method and len(methods) == 1:
        method = safe_code(methods[0])
    created = event.get("created")
    if type(created) is not int or not 0 < created < 253402300799:
        raise ValueError("invalid timestamp")
    return {
        "event_id": identifier(event.get("id"), "evt_"),
        "event_type": kind,
        "payment_id": identifier(obj.get("id"), "pi_"),
        "created": created,
        "status": safe_code(obj.get("status")),
        "method": method,
        "currency": safe_code(obj.get("currency")),
        "decline_code": safe_code(error.get("decline_code")),
        "error_code": safe_code(error.get("code")),
    }


def persist(e):
    with connect() as conn:
        inserted = conn.execute(
            """
            INSERT INTO payment_events
            (event_id, event_type, payment_id, stripe_created, status,
             method, currency, decline_code, error_code)
            VALUES (%(event_id)s, %(event_type)s, %(payment_id)s,
                    to_timestamp(%(created)s), %(status)s, %(method)s,
                    %(currency)s, %(decline_code)s, %(error_code)s)
            ON CONFLICT (event_id) DO NOTHING RETURNING event_id
        """,
            e,
        ).fetchone()
        conn.execute("INSERT INTO webhook_deliveries(event_id) VALUES (%s)", (e["event_id"],))
        if inserted:
            conn.execute("INSERT INTO outbox(event_id) VALUES (%s)", (e["event_id"],))
        return bool(inserted)


@app.get("/healthz")
def health():
    try:
        with connect() as conn:
            conn.execute("SELECT 1")
    except (psycopg.Error, KeyError):
        raise HTTPException(503, "database unavailable")
    return {"status": "ok"}


@app.post("/webhook")
async def webhook(request: Request):
    secret = os.getenv("STRIPE_WEBHOOK_SECRET", "")
    if not secret.startswith("whsec_"):
        raise HTTPException(503, "webhook not configured")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "payload too large")
        body.extend(chunk)
    try:
        payload = body.decode("utf-8")
        signature = request.headers.get("stripe-signature", "")
        stripe.WebhookSignature.verify_header(payload, signature, secret, 300)
        # The SDK checks old timestamps; reject excessively future-dated signatures too.
        timestamps = [part[2:] for part in signature.split(",") if part.startswith("t=")]
        if len(timestamps) != 1 or abs(time.time() - int(timestamps[0])) > 300:
            raise ValueError("invalid signature timestamp")
        event = json.loads(payload)
        if isinstance(event, dict) and event.get("type") == "issuing_authorization.request":
            raise ValueError("real-time authorization not supported")
        is_issuing = isinstance(event, dict) and event.get("type") in tuple(issuing.EVENT_TYPES)
        e = issuing.normalize(event) if is_issuing else normalize(event)
    except (ValueError, KeyError, TypeError, AttributeError, stripe.SignatureVerificationError):
        raise HTTPException(400, "invalid or non-sandbox event")
    if e is None:
        return {"status": "ignored"}
    # psycopg is synchronous; keep DB work off the ASGI event loop.
    try:
        new = await run_in_threadpool(persist_issuing if is_issuing else persist, e)
    except (psycopg.Error, KeyError):
        raise HTTPException(503, "persistence unavailable")
    return {"status": "accepted" if new else "duplicate"}


@app.get("/internal/events/{event_id}")
def evidence(event_id: str, request: Request):
    token = os.getenv("INTERNAL_API_TOKEN", "")
    supplied = request.headers.get("authorization", "")
    if not token or not hmac.compare_digest(supplied.encode(), ("Bearer " + token).encode()):
        raise HTTPException(401, "unauthorized")
    try:
        identifier(event_id, "evt_")
    except ValueError:
        raise HTTPException(400, "invalid event ID") from None
    try:
        with connect() as conn:
            event = conn.execute(
                "SELECT * FROM payment_events WHERE event_id = %s", (event_id,)
            ).fetchone()
            if event is None:
                raise HTTPException(404, "event not found")
            count = conn.execute(
                "SELECT count(*) AS deliveries FROM webhook_deliveries WHERE event_id = %s",
                (event_id,),
            ).fetchone()
    except (psycopg.Error, KeyError):
        raise HTTPException(503, "database unavailable") from None
    if count is None:
        raise HTTPException(503, "evidence unavailable")
    return {"event": event, "deliveries": count["deliveries"]}


def persist_issuing(e):
    with connect() as conn:
        return issuing.persist(conn, e)


@app.get("/internal/issuing/{oid}")
def issuing_evidence(oid: str, request: Request):
    token = os.getenv("INTERNAL_API_TOKEN", "")
    supplied = request.headers.get("authorization", "")
    if not token or not hmac.compare_digest(supplied.encode(), ("Bearer " + token).encode()):
        raise HTTPException(401, "unauthorized")
    try:
        with connect() as conn:
            report = issuing.history(conn, oid)
    except ValueError:
        raise HTTPException(400, "invalid Issuing identifier") from None
    except (psycopg.Error, KeyError):
        raise HTTPException(503, "database unavailable") from None
    if report is None:
        raise HTTPException(404, "Issuing evidence not found")
    return report
