"""Authenticated incident persistence and channel queue. No payment mutations."""

import hmac
import json
import os

import psycopg
from fastapi import FastAPI, HTTPException, Request
from psycopg.types.json import Jsonb

from app.investigate import investigate
from app.main import connect, identifier

app = FastAPI(title="Sandbox incident operations")


def channels():
    return [
        name
        for name, var in (("discord", "ENABLE_DISCORD"), ("gitlab", "ENABLE_GITLAB"))
        if os.getenv(var) == "1"
    ]


def persist_report(event_id, report, destinations):
    identifier(event_id, "evt_")
    # Reports contain only normalized evidence from the investigation service.
    if report["event_id"] != event_id:
        raise ValueError("report ID mismatch")
    with connect() as conn:
        conn.execute("SET LOCAL lock_timeout = '3000ms'")
        conn.execute(
            """
            INSERT INTO incident_reports(event_id, report, escalation_required)
            VALUES (%s,%s,%s) ON CONFLICT(event_id) DO NOTHING
        """,
            (
                event_id,
                Jsonb(json.loads(json.dumps(report, default=str))),
                report["escalation_required"],
            ),
        )
        saved = conn.execute(
            "SELECT escalation_required FROM incident_reports WHERE event_id=%s", (event_id,)
        ).fetchone()
        if saved is None:
            raise RuntimeError("incident report unavailable after insert")
        if saved["escalation_required"]:
            for channel in destinations:
                conn.execute(
                    """
                    INSERT INTO notification_jobs(event_id, channel)
                    VALUES (%s,%s) ON CONFLICT(event_id, channel) DO NOTHING
                """,
                    (event_id, channel),
                )


def process(event_id):
    identifier(event_id, "evt_")
    with connect() as conn:
        exists = conn.execute(
            "SELECT 1 FROM incident_reports WHERE event_id=%s", (event_id,)
        ).fetchone()
    if exists:
        return True
    report = investigate(event_id, review=False)
    if report is None:
        return False
    persist_report(event_id, report, channels())
    return True


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.post("/internal/incidents/{event_id}")
def ingest(event_id: str, request: Request):
    token = os.getenv("OPS_API_TOKEN", "")
    auth = request.headers.get("authorization", "")
    if not token or not hmac.compare_digest(auth.encode(), ("Bearer " + token).encode()):
        raise HTTPException(401, "unauthorized")
    try:
        if not process(event_id):
            raise HTTPException(404, "event not found")
    except ValueError:
        raise HTTPException(400, "invalid event ID")
    except (psycopg.Error, KeyError):
        raise HTTPException(503, "database unavailable")
    return {"event_id": event_id, "accepted": True}
