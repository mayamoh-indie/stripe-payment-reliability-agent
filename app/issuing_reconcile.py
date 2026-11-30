"""Daily synthetic partner comparison against observed Issuing webhook evidence."""

import argparse
import json
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import psycopg

from app import issuing, partner_reconcile
from app.main import connect

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 10000
GRACE = timedelta(hours=24)


def window(day):
    if not isinstance(day, str):
        raise ValueError("invalid UTC day")
    start = date.fromisoformat(day)
    if start.isoformat() != day:
        raise ValueError("expected ISO UTC day")
    begin = datetime.combine(start, time.min, tzinfo=timezone.utc)
    return begin, begin + timedelta(days=1)


def validate_feed(feed):
    if not isinstance(feed, dict) or set(feed) != {
        "source",
        "day",
        "complete",
        "row_count",
        "rows",
    }:
        raise ValueError("invalid feed manifest")
    if feed["source"] != "synthetic_partner_fixture" or type(feed["complete"]) is not bool:
        raise ValueError("synthetic partner feed only")
    window(feed["day"])
    rows = feed["rows"]
    if (
        not isinstance(rows, list)
        or len(rows) > MAX_ROWS
        or type(feed["row_count"]) is not int
        or feed["row_count"] != len(rows)
    ):
        raise ValueError("feed row count mismatch or limit")
    for row in rows:
        if not isinstance(row, dict) or set(row) != partner_reconcile.FIELDS:
            raise ValueError("invalid partner row")
        issuing.object_id(row["transaction_id"], "ipi_")
        issuing.currency(row["currency"])
        value = issuing.amount(row["amount_minor"])
        kind = row["kind"]
        if kind not in ("capture", "refund"):
            raise ValueError("invalid transaction kind")
        if (kind == "capture" and value <= 0) or (kind == "refund" and value >= 0):
            raise ValueError("invalid partner sign convention")
    return feed


def load(path):
    with Path(path).open("rb") as handle:
        content = handle.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise ValueError("feed byte limit exceeded")
    return validate_feed(json.loads(content))


def observed_rows(conn, start, end, as_of):
    """Cohort by created-event UTC day; use snapshots as of the event-time cutoff."""
    conn.execute("SET TRANSACTION READ ONLY")
    conn.execute("SET LOCAL statement_timeout = '5000ms'")
    return conn.execute(
        """
        WITH cohort AS (
            SELECT DISTINCT object_id FROM issuing_events
            WHERE event_type='issuing_transaction.created'
              AND stripe_created >= %s AND stripe_created < %s AND received_at <= %s
        )
        SELECT e.object_id,e.event_id,e.stripe_created,e.received_at,
               e.amount_minor,e.currency,e.transaction_type,e.authorization_id
        FROM issuing_events e JOIN cohort c USING(object_id)
        WHERE e.object_kind='transaction' AND e.stripe_created < %s
          AND e.received_at <= %s
        ORDER BY e.object_id,e.stripe_created DESC,e.event_id DESC
        LIMIT %s
        """,
        (start, end, as_of, end, as_of, MAX_ROWS + 1),
    ).fetchall()


def normalize_observed(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["object_id"]].append(row)
    normalized = []
    quarantine = {}
    fields = ("amount_minor", "currency", "transaction_type", "authorization_id")
    for oid, snapshots in sorted(grouped.items()):
        latest = max(row["stripe_created"] for row in snapshots)
        current = [row for row in snapshots if row["stripe_created"] == latest]
        row = current[0]
        if any(tuple(item[k] for k in fields) != tuple(row[k] for k in fields) for item in current):
            quarantine[oid] = "conflicting_latest_snapshots"
            continue
        value = row["amount_minor"]
        kind = row["transaction_type"]
        if not ((kind == "capture" and value < 0) or (kind == "refund" and value > 0)):
            quarantine[oid] = "unsupported_or_zero_provider_sign"
            continue
        # Explicit translation: Stripe ledger signs -> positive partner spend convention.
        normalized.append(
            {
                "transaction_id": oid,
                "currency": row["currency"],
                "amount_minor": -value,
                "kind": kind,
            }
        )
    return normalized, quarantine


def reconcile_day(feed, rows, as_of, internal_complete=False):
    validate_feed(feed)
    start, end = window(feed["day"])
    if as_of.tzinfo is None or as_of.utcoffset() != timedelta(0):
        raise ValueError("as_of must be UTC")
    mature = as_of >= end + GRACE
    blockers = []
    if not mature:
        blockers.append("window_not_mature")
    if not feed["complete"]:
        blockers.append("partner_completeness_not_attested")
    if not internal_complete:
        blockers.append("internal_completeness_not_attested")
    if len(rows) > MAX_ROWS:
        blockers.append("snapshot_limit_exceeded")
    result = {
        "provenance": "synthetic_partner_vs_observed_issuing_webhooks",
        "window_start": start.isoformat(),
        "window_end_exclusive": end.isoformat(),
        "observed_as_of": as_of.isoformat(),
        "coverage_blockers": blockers,
        "partner_row_count": len(feed["rows"]),
        "observed_snapshot_count": len(rows),
        "review_required": True,
        "comparison": None,
        "quarantined_objects": {},
        "late_snapshot_count": None,
        "limitations": "Operator attestations are not independent proof of completeness or loss.",
    }
    if "snapshot_limit_exceeded" in blockers:
        return result
    internal, quarantine = normalize_observed(rows)
    partner = [row for row in feed["rows"] if row["transaction_id"] not in quarantine]
    comparison = partner_reconcile.reconcile(internal, partner)
    comparison["provenance"] = result["provenance"]
    comparison["candidate_discrepancies_only"] = bool(blockers)
    result.update(
        comparison=comparison,
        quarantined_objects=quarantine,
        excluded_partner_rows=len(feed["rows"]) - len(partner),
        late_snapshot_count=sum(row["received_at"] >= end + GRACE for row in rows),
        review_required=bool(blockers or quarantine or comparison["review_required"]),
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("feed")
    parser.add_argument("--internal-complete", action="store_true", help="operator attestation")
    args = parser.parse_args()
    try:
        feed = load(args.feed)
        start, end = window(feed["day"])
    except (ValueError, OSError):
        parser.error("invalid synthetic partner manifest")
    as_of = datetime.now(timezone.utc)
    try:
        with connect() as conn:
            rows = observed_rows(conn, start, end, as_of)
    except (psycopg.Error, KeyError):
        parser.error("database unavailable")
    report = reconcile_day(feed, rows, as_of, args.internal_complete)
    print(json.dumps(report, indent=2))
    return 2 if report["review_required"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
