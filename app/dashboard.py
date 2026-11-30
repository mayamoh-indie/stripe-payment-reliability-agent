"""Local read-only operations dashboard. Counts are observed lab evidence, not Stripe KPIs."""

import hmac
import json
import os
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import LiteralString

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from app import readiness
from app.main import connect
from app.usage import instant

app = FastAPI(
    title="Reliability operations dashboard", docs_url=None, redoc_url=None, openapi_url=None
)
basic = HTTPBasic(auto_error=False)
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
}

# Fixed queries only; a single consistent, read-only snapshot. Outstanding work
# is counted irrespective of age, while activity is restricted to 24 hours.
QUERIES: dict[str, LiteralString] = {
    "payments": """
        SELECT count(*) AS events, count(DISTINCT payment_id) AS payment_objects,
            count(*) FILTER (WHERE event_type='payment_intent.payment_failed') AS failure_events,
            max(received_at) AS latest_receipt
        FROM payment_events WHERE received_at >= %s AND received_at <= %s
    """,
    "issuing": """
        SELECT count(*) AS snapshots,
            count(DISTINCT object_id) FILTER (WHERE object_kind='authorization') AS authorizations,
            count(DISTINCT object_id) FILTER (WHERE object_kind='transaction') AS transactions,
            count(DISTINCT object_id) FILTER (
                WHERE object_kind='transaction' AND authorization_id IS NULL
            ) AS observed_unlinked_objects,
            max(received_at) AS latest_receipt
        FROM issuing_events WHERE received_at >= %s AND received_at <= %s
    """,
    "usage": """
        SELECT count(*) AS events, coalesce(sum(input_tokens),0) AS input_tokens,
            coalesce(sum(output_tokens),0) AS output_tokens, max(received_at) AS latest_receipt
        FROM usage_events WHERE received_at >= %s AND received_at <= %s
    """,
}
QUEUE_QUERY = """
    SELECT
      (SELECT count(*) FROM outbox WHERE dispatched_at IS NULL
        AND dead_lettered_at IS NULL) AS pending_dispatch,
      (SELECT count(*) FROM outbox WHERE dead_lettered_at IS NOT NULL) AS dead_letters,
      (SELECT max(extract(epoch FROM (%s-created_at)))::bigint FROM outbox
        WHERE dispatched_at IS NULL AND dead_lettered_at IS NULL) AS oldest_pending_seconds,
      (SELECT count(*) FROM incident_reports WHERE escalation_required) AS escalation_snapshots,
      (SELECT count(*) FROM notification_jobs WHERE status='uncertain') AS uncertain_notifications,
      (SELECT count(*) FROM notification_jobs WHERE status='sending') AS sending_notifications,
      (SELECT count(*) FROM notification_jobs WHERE status='pending') AS pending_notifications,
      (SELECT count(*) FROM billing_deliveries WHERE status='accepted') AS accepted_meter_claims,
      (SELECT count(*) FROM billing_deliveries WHERE status='uncertain') AS uncertain_meter_claims,
      (SELECT count(*) FROM billing_deliveries WHERE status='sending') AS sending_meter_claims
"""


def snapshot(conn):
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    conn.execute("SET LOCAL statement_timeout = '3000ms'")
    clock = conn.execute("SELECT transaction_timestamp() AS now").fetchone()
    if clock is None:
        raise RuntimeError("database clock unavailable")
    now = clock["now"].astimezone(timezone.utc)
    start = now - timedelta(hours=24)
    sections = {}
    for name, query in QUERIES.items():
        row = conn.execute(query, (start, now)).fetchone()
        if row is None:
            raise RuntimeError("aggregate unavailable")
        row = dict(row)
        latest = row.pop("latest_receipt")
        sections[name] = {
            "state": "observed" if latest else "no_recent_evidence",
            "latest_receipt": latest.isoformat() if latest else None,
            "counts": {key: int(value) for key, value in row.items()},
        }
    queue = conn.execute(QUEUE_QUERY, (now,)).fetchone()
    if queue is None:
        raise RuntimeError("queue evidence unavailable")
    return {
        "provenance": "local_lab_database_including_possible_test_fixtures",
        "window_start": start.isoformat(),
        "observed_at": now.isoformat(),
        "sections": sections,
        "outstanding": dict(queue),
        "limitations": (
            "Observed receipts only; no traffic completeness, settlement accuracy, "
            "provider availability or incident resolution inferred. Accepted meter claims "
            "are not aggregated or invoiced usage."
        ),
    }


def evidence_section(directory, candidate, now):
    """Only read a fixed local operator-controlled manifest; never request-supplied paths."""
    if not directory or not readiness.hex_value(candidate, 40):
        return {"state": "not_configured", "decision": "NO_GO", "blockers": None}
    try:
        root = Path(directory)
        path = root / "manifest.json"
        if path.is_symlink():
            raise ValueError("unsafe manifest")
        manifest = json.loads(readiness.read_bytes(path))
        readiness.validate_manifest(manifest)
        if manifest["candidate_sha"] != candidate:
            raise ValueError("candidate mismatch")
        # Reassess at display time, not the possibly stale manifest timestamp.
        manifest["as_of"] = now.isoformat()
        result = readiness.assess(manifest, root)
    except (OSError, ValueError, TypeError):
        return {"state": "invalid_or_unavailable", "decision": "NO_GO", "blockers": None}
    return {
        "state": "local_attestations_unverified",
        "decision": result["decision"],
        "blockers": len(result["blockers"]),
        "gates": result["gates"],
        "approvals": result["approvals"],
    }


def migration_section(directory):
    """Read a bounded CI report, label as synthetic, expose aggregate status only."""
    if not directory:
        return {"state": "not_configured"}
    try:
        path = Path(directory) / "migration-rehearsal.json"
        if path.is_symlink():
            raise ValueError("unsafe artifact")
        record = json.loads(readiness.read_bytes(path))
        if (
            not isinstance(record, dict)
            or record.get("provenance") != "synthetic_migration_dry_run"
        ):
            raise ValueError("unexpected artifact")
        source_count = record.get("source_rows")
        staged_count = record.get("staged_rows")
        blockers = record.get("blockers")
        ready = record.get("ready_for_rehearsal")
        if (
            type(source_count) is not int
            or type(staged_count) is not int
            or not 0 <= source_count <= 10000
            or not 0 <= staged_count <= 10000
            or not isinstance(blockers, list)
            or type(ready) is not bool
            or ready != (not blockers)
            or staged_count > source_count
            or (ready and (source_count == 0 or source_count != staged_count))
        ):
            raise ValueError("inconsistent artifact")
        return {
            "state": "synthetic_artifact_unverified",
            "source_rows": source_count,
            "staged_rows": staged_count,
            "blocker_count": len(blockers),
            "ready_for_rehearsal": ready,
        }
    except (OSError, ValueError, TypeError):
        return {"state": "invalid_or_unavailable"}


def report_section(directory, kind, now):
    """Summarize only fixed, unverified operator reports; never infer provider health."""
    if not directory:
        return {"state": "not_configured"}
    expected = {
        "partner": ("synthetic_partner_vs_observed_issuing_webhooks", "observed_as_of"),
        "anomalies": (
            "observed_created_webhook_objects_with_operator_attestation",
            "observed_as_of",
        ),
        "billing": ("local_rating_vs_sandbox_provider_evidence", "observed_at"),
    }
    provenance, time_key = expected[kind]
    try:
        path = Path(directory) / (kind + ".json")
        if path.is_symlink():
            raise ValueError("unsafe report")
        record = json.loads(readiness.read_bytes(path))
        if (
            not isinstance(record, dict)
            or record.get("provenance") != provenance
            or type(record.get("review_required")) is not bool
        ):
            raise ValueError("invalid report")
        observed = instant(record.get(time_key))
        if observed > now or now - observed > timedelta(hours=24):
            return {"state": "stale_or_future_report", "review_required": True}
        result = {
            "state": "operator_report_unverified",
            "observed_at": observed.isoformat(),
            "review_required": record["review_required"],
        }
        for key in {
            "partner": ("coverage_blockers",),
            "anomalies": ("alerts", "missing_or_unattested_days", "unassessed_metrics"),
            "billing": ("blockers", "candidate_findings"),
        }[kind]:
            values = record.get(key)
            if not isinstance(values, list):
                raise ValueError("invalid finding list")
            result[key + "_count"] = len(values)
        return result
    except (OSError, ValueError, TypeError):
        return {"state": "invalid_or_unavailable", "review_required": True}


def collect():
    with connect() as conn:
        result = snapshot(conn)
    directory = os.getenv("DASHBOARD_EVIDENCE_DIR")
    now = datetime.now(timezone.utc)
    result["migration"] = migration_section(directory)
    for kind in ("partner", "anomalies", "billing"):
        result[kind] = report_section(directory, kind, now)
    result["readiness"] = evidence_section(directory, os.getenv("DASHBOARD_CANDIDATE_SHA"), now)
    return result


def table(values):
    return (
        "<table>"
        + "".join(
            "<tr><th>"
            + escape(str(key).replace("_", " "))
            + "</th><td>"
            + escape("Not observed" if value is None else str(value))
            + "</td></tr>"
            for key, value in values.items()
        )
        + "</table>"
    )


def render(data):
    sections = []
    for name, section in data["sections"].items():
        sections.append(
            "<section><h2>"
            + escape(name.title())
            + " · last 24h</h2>"
            + table(
                {
                    "state": section["state"],
                    "latest receipt": section["latest_receipt"],
                    **section["counts"],
                }
            )
            + "</section>"
        )
    for title, key in (
        ("Outstanding work and historical flags", "outstanding"),
        ("Partner reconciliation · synthetic report", "partner"),
        ("Issuing anomaly assessment · operator report", "anomalies"),
        ("Billing reconciliation · operator report", "billing"),
        ("Migration · synthetic report", "migration"),
        ("Launch readiness · local attestations", "readiness"),
    ):
        sections.append("<section><h2>" + title + "</h2>" + table(data[key]) + "</section>")
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Reliability operations lab</title><style>"
        "body{font:16px system-ui,sans-serif;margin:0;background:#f3f5fa;color:#172338}"
        "main{max-width:1100px;margin:auto;padding:24px}h1{font-size:28px;margin:0 0 12px}"
        "h2{font-size:18px;margin:0 0 13px}article{display:grid;gap:16px;"
        "grid-template-columns:repeat(auto-fit,minmax(min(100%,310px),1fr))}"
        "section{background:white;border:1px solid #dce2ec;border-radius:10px;padding:18px}"
        "table{width:100%;border-collapse:collapse;overflow-wrap:anywhere}"
        "th,td{text-align:left;padding:8px;border-bottom:1px solid #e5e9f1;font-size:14px}"
        "th{font-weight:500;color:#43536b}td{font-variant-numeric:tabular-nums}"
        "p{line-height:1.5}a{color:#4231a6}</style></head><body><main>"
        "<h1>Financial Integration &amp; AI Operations</h1>"
        "<p>Sandbox lab · read-only · local evidence may include synthetic fixtures.</p>"
        "<p>Snapshot: " + escape(data["observed_at"]) + " · UTC</p>"
        "<p>"
        + escape(data["limitations"])
        + "</p><article>"
        + "".join(sections)
        + '</article><p><a href="/">Refresh snapshot</a> · '
        '<a href="/api/summary">JSON evidence</a></p></main></body></html>'
    )


async def authorized(request: Request):
    token = os.getenv("DASHBOARD_TOKEN", "")
    if not token:
        return Response("Dashboard not configured", status_code=503, headers=HEADERS)
    try:
        credentials = await basic(request)
    except HTTPException:
        credentials = None
    if (
        credentials is not None
        and hmac.compare_digest(credentials.username.encode(), b"dashboard")
        and hmac.compare_digest(credentials.password.encode(), token.encode())
    ):
        return None
    return Response(
        "Unauthorized",
        status_code=401,
        headers={**HEADERS, "WWW-Authenticate": 'Basic realm="Local reliability dashboard"'},
    )


@app.get("/")
async def index(request: Request):
    denied = await authorized(request)
    if denied is not None:
        return denied
    try:
        data = await run_in_threadpool(collect)
    except (psycopg.Error, KeyError, RuntimeError):
        return HTMLResponse("Database evidence unavailable", status_code=503, headers=HEADERS)
    return HTMLResponse(render(data), headers=HEADERS)


@app.get("/api/summary")
async def summary(request: Request):
    denied = await authorized(request)
    if denied is not None:
        return denied
    from starlette.concurrency import run_in_threadpool

    try:
        data = await run_in_threadpool(collect)
    except (psycopg.Error, KeyError, RuntimeError):
        return JSONResponse({"state": "database_unavailable"}, status_code=503, headers=HEADERS)
    return JSONResponse(data, headers=HEADERS)
