"""Observed daily Issuing trends; thresholds are local lab policy, not Stripe SLOs."""

import argparse
import json
from datetime import datetime, timedelta, timezone

import psycopg

from app.issuing_reconcile import GRACE, window
from app.main import connect

BASELINE_DAYS = 7
MIN_AUTHORIZATIONS = 20
MIN_BASELINE_TRANSACTIONS = 20


def observed_daily(conn, day, as_of):
    start, end = window(day)
    conn.execute("SET TRANSACTION READ ONLY")
    conn.execute("SET LOCAL statement_timeout = '5000ms'")
    return conn.execute(
        """
        WITH objects AS (
            SELECT (stripe_created AT TIME ZONE 'UTC')::date AS day,
                object_id,object_kind,bool_and(approved) AS all_approved,
                bool_or(approved) AS any_approved
            FROM issuing_events
            WHERE stripe_created >= %s AND stripe_created < %s AND received_at <= %s
              AND event_type IN ('issuing_authorization.created','issuing_transaction.created')
            GROUP BY day,object_id,object_kind
        )
        SELECT day,
            count(*) FILTER (WHERE object_kind='transaction') AS transactions,
            count(*) FILTER (WHERE object_kind='authorization') AS authorizations,
            count(*) FILTER (WHERE object_kind='authorization' AND NOT any_approved) AS declines,
            count(*) FILTER (WHERE object_kind='authorization' AND
              (all_approved IS DISTINCT FROM any_approved OR any_approved IS NULL)) AS ambiguous
        FROM objects GROUP BY day ORDER BY day
        """,
        (start - timedelta(days=BASELINE_DAYS), end, as_of),
    ).fetchall()


def assess(day, rows, complete_days, as_of):
    """Never zero-fill missing days, and never alert on an unverified baseline."""
    start, end = window(day)
    expected = [(start.date() - timedelta(days=i)).isoformat() for i in range(1, BASELINE_DAYS + 1)]
    by_day = {str(row["day"]): row for row in rows}
    missing = [key for key in [day, *expected] if key not in by_day or key not in complete_days]
    result = {
        "day": day,
        "provenance": "observed_created_webhook_objects_with_operator_attestation",
        "missing_or_unattested_days": missing,
        "window_mature": as_of >= end + GRACE,
        "observed_as_of": as_of.isoformat(),
        "alerts": [],
        "evaluated_metrics": [],
        "unassessed_metrics": [],
        "review_required": True,
        "limitations": "Observed created events only; not proof of complete provider volume.",
    }
    if missing or not result["window_mature"]:
        return result
    current = by_day[day]
    baseline = [by_day[key] for key in expected]
    result["current_counts"] = dict(current)
    total = sum(row["transactions"] for row in baseline)
    result["baseline_transaction_count"] = total
    if total >= BASELINE_DAYS * MIN_BASELINE_TRANSACTIONS:
        result["evaluated_metrics"].append("transaction_volume")
        # Integer comparison avoids rounding drift; inclusive 50% drop / 200% rise.
        scaled = current["transactions"] * BASELINE_DAYS
        if scaled * 2 <= total or scaled >= total * 2:
            result["alerts"].append("observed_transaction_volume_shift")
    else:
        result["unassessed_metrics"].append("transaction_volume")
    auth_count = sum(row["authorizations"] for row in baseline)
    declines = sum(row["declines"] for row in baseline)
    result["baseline_authorization_count"] = auth_count
    result["baseline_decline_count"] = declines
    if (
        current["authorizations"] >= MIN_AUTHORIZATIONS
        and auth_count >= BASELINE_DAYS * MIN_AUTHORIZATIONS
        and not any(row["ambiguous"] for row in [current, *baseline])
    ):
        result["evaluated_metrics"].append("authorization_decline_rate")
        # Current decline rate >= 20% AND at least 10 percentage points above baseline.
        n, d = current["authorizations"], current["declines"]
        if d * 5 >= n and (d * auth_count - declines * n) * 10 >= n * auth_count:
            result["alerts"].append("observed_authorization_decline_rate_spike")
    else:
        result["unassessed_metrics"].append("authorization_decline_rate")
    result["review_required"] = bool(result["alerts"] or result["unassessed_metrics"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day")
    parser.add_argument("--complete-day", action="append", default=[], help="operator attestation")
    args = parser.parse_args()
    try:
        window(args.day)
        for day in args.complete_day:
            window(day)
    except ValueError:
        parser.error("invalid UTC day")
    as_of = datetime.now(timezone.utc)
    try:
        with connect() as conn:
            rows = observed_daily(conn, args.day, as_of)
    except (psycopg.Error, KeyError):
        parser.error("database unavailable")
    result = assess(args.day, rows, set(args.complete_day), as_of)
    print(json.dumps(result, default=str, indent=2))
    return 2 if result["review_required"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
